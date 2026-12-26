"""FastAPI exception handlers for ``AppException`` and unhandled errors."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware import Middleware

from tempest_fastapi_sdk.api._handler_support import (
    _DEFAULT_LOGGER,
    _ErrorHandler,
    _FlagGatedHandler,
    _logged,
    _notify_after_response,
    _traceback_for_response,
)
from tempest_fastapi_sdk.api._handler_support import (
    VALIDATION_ERROR_CODE as VALIDATION_ERROR_CODE,
)
from tempest_fastapi_sdk.api._handler_support import (
    AppExceptionHandler as AppExceptionHandler,
)
from tempest_fastapi_sdk.api._handler_support import (
    HTTPExceptionHandler as HTTPExceptionHandler,
)
from tempest_fastapi_sdk.api._handler_support import (
    ServerErrorCallback as ServerErrorCallback,
)
from tempest_fastapi_sdk.api._handler_support import (
    UnhandledExceptionHandler as UnhandledExceptionHandler,
)
from tempest_fastapi_sdk.api._handler_support import (
    ValidationExceptionHandler as ValidationExceptionHandler,
)
from tempest_fastapi_sdk.api._handler_support import (
    logger as logger,
)
from tempest_fastapi_sdk.api._http_handlers import (
    make_http_exception_handler as make_http_exception_handler,
)
from tempest_fastapi_sdk.api._http_handlers import (
    make_validation_exception_handler as make_validation_exception_handler,
)
from tempest_fastapi_sdk.api.error_docs import describe_validation_envelope
from tempest_fastapi_sdk.api.error_envelope_builder import (
    ErrorEnvelopeBuilder,
    ErrorEnvelopeContext,
    _render_envelope,
)
from tempest_fastapi_sdk.api.error_locale import (
    LocaleResolver,
    _resolve_request_locale,
)
from tempest_fastapi_sdk.api.middlewares.error_envelope import (
    ErrorEnvelopeMiddleware,
    _skip_enveloped,
)
from tempest_fastapi_sdk.api.redaction import (
    ExceptionRedactor,
    redact_rejected_values,
)
from tempest_fastapi_sdk.core.context import get_request_id
from tempest_fastapi_sdk.core.logging import HTTP_500_MARKER
from tempest_fastapi_sdk.core.url_redaction import redact_request_url
from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.i18n import (
    DEFAULT_LOCALE,
    MessageCatalog,
)


def make_app_exception_handler(
    *,
    log_level: int = logging.INFO,
    catalog: MessageCatalog | None = None,
    default_locale: str = DEFAULT_LOCALE,
    locale_resolver: LocaleResolver | None = None,
    logger: logging.Logger | None = None,
    on_server_error: ServerErrorCallback | None = None,
    redact_exception: ExceptionRedactor | None = redact_rejected_values,
    envelope_builder: ErrorEnvelopeBuilder | None = None,
) -> AppExceptionHandler:
    """Build the handler for :class:`AppException` subclasses.

    Serializes the exception to the SDK envelope and emits an
    ``INFO``-level log line (no traceback — 4xx is normal client
    flow). ``5xx`` ``AppException`` subclasses bump up to
    ``log_level`` with a traceback and the
    :data:`HTTP_500_MARKER` flag so ``500.log`` captures them.

    An exception class that declares its own ``log_level`` (an expected
    answer, such as ``503 INTEGRATION_DISABLED``) is logged at that level
    instead, with no traceback, no marker and no ``on_server_error`` call.

    When a ``catalog`` is supplied, the ``detail`` field is localized:
    the locale comes from ``locale_resolver`` when it names one the
    catalog supports, otherwise it is negotiated from the request's
    ``Accept-Language`` header (falling back to ``default_locale``), and
    the exception's
    ``message_key`` (or its ``code``) is resolved against the catalog.
    A missing translation falls back to the exception's literal
    ``detail``, so partial catalogs never blank out a message.

    An exception that declares a ``field`` adds it to the envelope, so a
    409 or a 401 about one input says which one. The key is omitted
    (never ``null``) when there is no culprit input, which is also the
    correct answer for invalid credentials — naming the field there
    turns the response into an account-enumeration oracle.

    Args:
        log_level (int): Level used **only** for 5xx ``AppException``
            records (the 4xx path always logs at ``INFO`` regardless,
            since elevating client errors to WARN/ERROR adds noise).
            Defaults to :data:`logging.INFO`; pass ``logging.ERROR``
            (or pass ``log_level=logging.ERROR`` through
            :func:`register_exception_handlers`) when 5xx
            ``AppException`` subclasses should trigger paging.
        catalog (MessageCatalog | None): Message catalog used to
            localize ``detail``. ``None`` keeps the literal message.
        default_locale (str): Locale used when ``Accept-Language`` is
            absent or matches nothing in the catalog.
        locale_resolver (LocaleResolver | None): Optional callable taking
            the request and returning a locale tag (or ``None`` to fall
            back to ``Accept-Language`` negotiation). Takes precedence over
            ``Accept-Language`` whenever it returns a locale the catalog
            supports. See :func:`make_locale_resolver`.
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

    Returns:
        AppExceptionHandler: An async ``(request, exc) -> JSONResponse``
        callable.

    Notes:
        The request id is looked up in three places, in order: the
        contextvar, which :class:`~tempest_fastapi_sdk.api.RequestIDMiddleware`
        binds; the inbound ``X-Request-ID`` header, for an app whose
        correlation id comes from a third-party ``BaseHTTPMiddleware``,
        which spawns a child task whose contextvars do not always reach the
        exception handler; and finally ``None``.
    """

    log: logging.Logger = _DEFAULT_LOGGER if logger is None else logger

    async def _handler(
        request: Request,
        exc: AppException,
    ) -> JSONResponse:
        request_id = (
            get_request_id()
            or request.headers.get("X-Request-ID")
            or request.headers.get("x-request-id")
        )
        declared_level = type(exc).log_level
        is_server_error = exc.status_code >= 500 and declared_level is None
        extra: dict[str, Any] = {
            "request_id": request_id,
            "path": redact_request_url(request.url.path),
            "status_code": exc.status_code,
            "code": exc.code,
        }
        if is_server_error:
            extra[HTTP_500_MARKER] = True
        if declared_level is not None:
            level = declared_level
        elif is_server_error:
            level = log_level
        else:
            level = logging.INFO
        log.log(
            level,
            "AppException %s (%s) during %s %s: %s",
            exc.status_code,
            exc.code,
            request.method,
            redact_request_url(request.url.path),
            exc.detail,
            exc_info=_logged(exc, redact_exception) if is_server_error else None,
            extra=extra,
        )
        detail = exc.detail
        if catalog is not None:
            locale = _resolve_request_locale(
                request,
                catalog,
                default_locale=default_locale,
                locale_resolver=locale_resolver,
            )
            localized = catalog.resolve(
                exc.message_key or exc.code,
                locale,
                exc.message_params,
            )
            if localized is not None:
                detail = localized
        content: dict[str, Any] = {
            "detail": detail,
            "code": exc.code,
            "details": exc.details,
        }
        if exc.field is not None:
            content["field"] = exc.field
        body: object = content
        if envelope_builder is not None:
            body = _render_envelope(
                envelope_builder,
                ErrorEnvelopeContext(
                    status_code=exc.status_code,
                    code=exc.code,
                    detail=detail,
                    details=exc.details,
                    field=exc.field,
                    request=request,
                    request_id=request_id,
                    exception=exc,
                ),
                fallback=content,
                log=log,
            )
        return JSONResponse(
            status_code=exc.status_code,
            content=body,
            headers=exc.headers,
            background=(
                _notify_after_response(on_server_error, request, exc, log)
                if is_server_error
                else None
            ),
        )

    return _handler


async def app_exception_handler(
    request: Request,
    exc: AppException,
) -> JSONResponse:
    """Default :class:`AppException` handler (logs at INFO).

    Thin wrapper around :func:`make_app_exception_handler` kept for
    backwards compatibility with code that imports the handler
    callable directly.

    Args:
        request (Request): The incoming HTTP request.
        exc (AppException): The exception raised.

    Returns:
        JSONResponse: The serialized response.
    """
    handler = make_app_exception_handler()
    response: JSONResponse = await handler(request, exc)
    return response


def make_unhandled_exception_handler(
    *,
    log_traceback: bool = True,
    include_traceback: bool = False,
    log_level: int = logging.ERROR,
    logger: logging.Logger | None = None,
    on_server_error: ServerErrorCallback | None = None,
    redact_exception: ExceptionRedactor | None = redact_rejected_values,
    envelope_builder: ErrorEnvelopeBuilder | None = None,
) -> UnhandledExceptionHandler:
    """Build the catch-all handler for non-:class:`AppException` errors.

    Default FastAPI/Starlette behavior on uncaught exceptions is to
    return a bare ``Internal Server Error`` string and emit nothing
    beyond the access log line — the actual traceback never reaches
    the logger and never reaches the operator. This handler closes
    that gap:

    1. Logs the failure at ``log_level`` (ERROR by default) under the
       ``tempest_fastapi_sdk.api.handlers`` logger. When
       ``log_traceback=True`` (the default), the full traceback is
       attached via ``exc_info`` so the application's
       ``LogUtils`` / ``configure_logging`` setup serializes it. The
       record is flagged with
       :data:`tempest_fastapi_sdk.core.logging.HTTP_500_MARKER` so
       ``configure_logging(log_dir=...)`` can route it to a dedicated
       ``500.log``.
    2. Returns the canonical SDK JSON envelope with
       ``code="INTERNAL_SERVER_ERROR"`` and ``status_code=500``.
    3. When ``include_traceback=True`` (development only) appends
       the formatted traceback under ``details.traceback`` so the
       failure is visible in the browser too. It goes through
       ``redact_exception`` and the text policy of the log, so a value
       hidden in the log is not in the body either. Leave it off in
       production all the same — the body still shows module paths and
       source lines.

    Args:
        log_traceback (bool): Whether to attach the full traceback to
            the log record via ``exc_info``. Defaults to ``True`` — we
            want operators to see the cause every time. Pass ``False``
            only when the trace would be noisy AND the failure is
            already being captured elsewhere (e.g. an APM agent).
        include_traceback (bool): Whether to surface the traceback in
            the *response body*. Off in production.
        log_level (int): Logging level used by the catch-all handler.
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

    Returns:
        UnhandledExceptionHandler: An async
        ``(request, exc) -> JSONResponse`` callable ready to pass to
        :meth:`FastAPI.add_exception_handler`.
    """

    log: logging.Logger = _DEFAULT_LOGGER if logger is None else logger

    async def _handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = (
            get_request_id()
            or request.headers.get("X-Request-ID")
            or request.headers.get("x-request-id")
        )
        log.log(
            log_level,
            "Unhandled exception during %s %s",
            request.method,
            redact_request_url(request.url.path),
            exc_info=_logged(exc, redact_exception) if log_traceback else None,
            extra={
                "request_id": request_id,
                "path": redact_request_url(request.url.path),
                HTTP_500_MARKER: True,
            },
        )
        body: dict[str, Any] = {
            "detail": "Internal server error",
            "code": "INTERNAL_SERVER_ERROR",
            "details": ({"request_id": request_id} if request_id else {}),
        }
        if include_traceback:
            body["details"]["traceback"] = _traceback_for_response(
                exc, redact_exception, log
            )
        content: object = body
        if envelope_builder is not None:
            content = _render_envelope(
                envelope_builder,
                ErrorEnvelopeContext(
                    status_code=500,
                    code="INTERNAL_SERVER_ERROR",
                    detail="Internal server error",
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
            status_code=500,
            content=content,
            background=_notify_after_response(on_server_error, request, exc, log),
        )

    return _handler


def register_exception_handlers(
    app: FastAPI,
    *,
    log_traceback: bool = True,
    include_traceback: bool = False,
    log_level: int = logging.ERROR,
    catalog: MessageCatalog | None = None,
    default_locale: str = DEFAULT_LOCALE,
    locale_resolver: LocaleResolver | None = None,
    logger: logging.Logger | None = None,
    on_server_error: ServerErrorCallback | None = None,
    envelope_validation_errors: bool = False,
    envelope_client_errors: bool = False,
    redact_exception: ExceptionRedactor | None = redact_rejected_values,
    envelope_builder: ErrorEnvelopeBuilder | None = None,
    reraise_server_exceptions: bool = False,
) -> None:
    """Register the SDK's exception handlers on a FastAPI app.

    Wires three handlers, in order of specificity:

    * :class:`AppException` → :func:`app_exception_handler`. Every
      domain-specific subclass returned by routers, services and
      repositories is serialized consistently.
    * :class:`starlette.exceptions.HTTPException` →
      :func:`make_http_exception_handler` factory. ``raise
      HTTPException(500, ...)`` would otherwise bypass the SDK's
      catch-all (Starlette intercepts HTTPException inside its own
      middleware), so this handler restores the log + envelope
      behavior for 5xx HTTPExceptions while leaving 4xx untouched.
    * :class:`Exception` (catch-all) → traceback logger + generic
      500 envelope. Without this, FastAPI's default returns the
      string ``"Internal Server Error"`` with no log entry beyond
      the access line, leaving operators blind to real failures.

    The catch-all is also installed as
    :class:`~tempest_fastapi_sdk.api.ErrorEnvelopeMiddleware`, appended as the
    **innermost** user middleware. Starlette runs the ``Exception``
    handler inside ``ServerErrorMiddleware``, outside every middleware
    the app added, so on its own the 500 envelope never passes through
    ``CORSMiddleware``: it leaves without ``Access-Control-Allow-Origin``
    and without ``X-Request-ID``, the browser discards it, and ``fetch``
    rejects with ``TypeError: Failed to fetch``. From the innermost slot
    every middleware decorates the 500 as it decorates a 200, whatever
    order ``add_middleware``, :func:`~tempest_fastapi_sdk.api.apply_cors` and
    this function are called in — ``add_middleware`` always inserts
    outside it. The handler stays registered for an exception raised by
    a middleware itself, which the innermost layer cannot see, and skips
    the exception the layer already answered, so each 500 is logged and
    reported to ``on_server_error`` once.

    The ``HTTPException`` and ``RequestValidationError`` handlers first
    check the :func:`~tempest_fastapi_sdk.flags.make_flag_dependency`
    gates of the matched route: FastAPI decodes the body before it
    resolves dependencies, so a closed route would otherwise answer
    malformed JSON with ``422``. When a gate fails, its error is answered
    instead. Without ``envelope_validation_errors`` /
    ``envelope_client_errors`` the validation handler wraps whatever
    ``RequestValidationError`` handler the app already had (FastAPI's
    default unless one was registered before this call).

    Args:
        app (FastAPI): The FastAPI application to wire.
        log_traceback (bool): Whether the 5xx handlers attach the
            full traceback to the log record. Defaults to ``True``
            (always emit the trace). Pass ``False`` to silence the
            trace when an APM / Sentry / equivalent is already
            capturing the failure.
        include_traceback (bool): When ``True``, the unhandled-500
            response body includes the formatted traceback under
            ``details.traceback``. Use only in development.
        log_level (int): Logging level used by the 5xx handlers.
            Defaults to :data:`logging.ERROR`.
        catalog (MessageCatalog | None): When set, the
            :class:`AppException` handler localizes ``detail`` against
            this catalog (see :func:`make_app_exception_handler`). Use
            :func:`tempest_fastapi_sdk.exceptions.default_message_catalog` for the
            built-in PT-BR + EN strings, optionally
            :meth:`MessageCatalog.merge`-d with domain codes.
        default_locale (str): Locale used when ``Accept-Language`` is
            absent or unmatched. Defaults to ``"pt-BR"``.
        locale_resolver (LocaleResolver | None): Optional callable taking
            the request and returning a locale tag (or ``None`` to fall
            back to ``Accept-Language`` negotiation). Forwarded to the
            :class:`AppException`, :class:`HTTPException` and
            :class:`RequestValidationError` handlers. Pass
            :func:`make_locale_resolver` to read ``?lang=``,
            ``request.state.locale`` and ``request.state.user.locale``
            before falling back to ``Accept-Language``.
        logger (logging.Logger | None): Where every handler logs.
            ``None`` uses the SDK's own logger, which a service
            configuring ``LogUtils(..., scope="logger")`` does not cover.
            Pass ``LogUtils(...).logger``. See
            :func:`make_unhandled_exception_handler` for the measurement.
        on_server_error (ServerErrorCallback | None): Called with
            ``(request, exc)`` after any 5xx response is built, as a
            background task. Fires on all three 5xx paths and never on a
            4xx; a failure inside it is logged and swallowed.
        envelope_validation_errors (bool): Whether to register the
            :class:`fastapi.exceptions.RequestValidationError` handler,
            putting the ``422`` in the envelope and localizing it by
            pydantic error type. Also rewrites the ``HTTPValidationError``
            component of the OpenAPI schema so it does not contradict the
            runtime. Off by default: the 422 body changes shape, which
            breaks a client that models ``detail`` as an array.
        envelope_client_errors (bool): Whether **every** 4xx answers the
            envelope — the ``422`` included, so this implies
            ``envelope_validation_errors``. A raw
            ``HTTPException(403)``, the ``401`` from a security
            dependency, an unknown route and a wrong method all reach
            this SDK's handler and answered a bare
            ``{"detail": "<English phrase>"}`` with no ``code`` before
            v0.285.0. Off by default for the same reason as above.

            A ``detail`` the caller wrote is **preserved**; only the
            framework's own status phrase is localized. See
            :func:`make_http_exception_handler`.
        redact_exception (ExceptionRedactor | None): Maps the caught
            exception to the one the 5xx log records of all three handlers carries in
            ``exc_info``. Defaults to
            :func:`~tempest_fastapi_sdk.api.redact_rejected_values`, which
            replaces a ``sqlalchemy.exc.DBAPIError`` or a validation error
            anywhere in the chain with a summary: the Postgres ``DETAIL``
            line quotes the value the client sent, which
            ``hide_parameters=True`` does not remove, and pydantic prints
            ``input_value``. ``None`` logs the exception as raised. The response and
            ``on_server_error`` always receive the original.
        envelope_builder (ErrorEnvelopeBuilder | None): Builds the body of
            every error response from an
            :class:`~tempest_fastapi_sdk.api.ErrorEnvelopeContext` — the
            :class:`AppException`, every :class:`HTTPException` (4xx
            included, so an unknown route and a wrong method too, as if
            ``envelope_client_errors`` were on), the unhandled ``500`` and,
            when its handler is registered, the ``422``. Status code and
            headers are kept. A builder that raises is logged and the SDK
            envelope is answered instead. ``None`` keeps the SDK envelope.
            The OpenAPI schema keeps describing the SDK envelope.
        reraise_server_exceptions (bool): Re-raise an unhandled exception
            after its 500 envelope was sent, as Starlette's
            ``ServerErrorMiddleware`` does. Defaults to ``False``: the
            handler already logged and reported it, and re-raising makes
            the ASGI server log the traceback again and, under uvicorn,
            close the keep-alive connection of every failing request. Turn
            it on when a ``TestClient`` with the default
            ``raise_server_exceptions=True`` should raise the exception in
            a test. A stream that breaks after its response started is
            re-raised either way, so the server drops the connection. See
            :class:`~tempest_fastapi_sdk.api.ErrorEnvelopeMiddleware`.

    Raises:
        RuntimeError: If ``app`` already built its middleware stack
            (it served a request or started), where a new layer can no
            longer be added. Checked before anything is registered, so a
            refused call leaves ``app`` untouched.

    Notes:
        Calling this twice installs the envelope layer once; the second
        call replaces the handler it renders with.

        Starlette types ``add_exception_handler`` to accept only callables
        keyed by the broad ``Exception``, while these handlers narrow their
        second argument to ``AppException`` / ``StarletteHTTPException`` for
        the SDK consumer's benefit. The ``type: ignore`` at each call is
        therefore safe: the narrowing is exactly what the registration key
        guarantees.
    """
    if app.middleware_stack is not None:
        raise RuntimeError(
            "register_exception_handlers() must run before the application "
            "starts: its middleware stack is already built",
        )
    app_handler: AppExceptionHandler = make_app_exception_handler(
        log_level=log_level,
        catalog=catalog,
        default_locale=default_locale,
        locale_resolver=locale_resolver,
        logger=logger,
        on_server_error=on_server_error,
        redact_exception=redact_exception,
        envelope_builder=envelope_builder,
    )
    app.add_exception_handler(AppException, app_handler)  # type: ignore[arg-type]
    app.add_exception_handler(
        StarletteHTTPException,
        _FlagGatedHandler(
            make_http_exception_handler(
                log_traceback=log_traceback,
                log_level=log_level,
                logger=logger,
                on_server_error=on_server_error,
                catalog=catalog,
                default_locale=default_locale,
                locale_resolver=locale_resolver,
                envelope_client_errors=envelope_client_errors,
                redact_exception=redact_exception,
                envelope_builder=envelope_builder,
            ),
            app_handler,
        ),
    )
    unhandled_handler: UnhandledExceptionHandler = make_unhandled_exception_handler(
        log_traceback=log_traceback,
        include_traceback=include_traceback,
        log_level=log_level,
        logger=logger,
        on_server_error=on_server_error,
        redact_exception=redact_exception,
        envelope_builder=envelope_builder,
    )
    app.add_exception_handler(Exception, _skip_enveloped(unhandled_handler))
    envelope_layer: object = ErrorEnvelopeMiddleware
    app.user_middleware[:] = [
        entry for entry in app.user_middleware if entry.cls is not envelope_layer
    ]
    app.user_middleware.append(
        Middleware(
            ErrorEnvelopeMiddleware,
            handler=unhandled_handler,
            reraise=reraise_server_exceptions,
        ),
    )
    validation_handler: _ErrorHandler
    if envelope_validation_errors or envelope_client_errors:
        validation_handler = make_validation_exception_handler(
            catalog=catalog,
            default_locale=default_locale,
            locale_resolver=locale_resolver,
            logger=logger,
            envelope_builder=envelope_builder,
        )
        describe_validation_envelope(app)
    else:
        validation_handler = app.exception_handlers.get(
            RequestValidationError,
            request_validation_exception_handler,
        )
        if isinstance(validation_handler, _FlagGatedHandler):
            validation_handler = validation_handler.inner
    app.add_exception_handler(
        RequestValidationError,
        _FlagGatedHandler(validation_handler, app_handler),
    )


__all__: list[str] = [
    "VALIDATION_ERROR_CODE",
    "ServerErrorCallback",
    "ValidationExceptionHandler",
    "app_exception_handler",
    "make_app_exception_handler",
    "make_http_exception_handler",
    "make_unhandled_exception_handler",
    "make_validation_exception_handler",
    "register_exception_handlers",
]
