"""Shared pieces of the SDK's exception handlers.

The logger, the handler type aliases, the envelope codes and the small
helpers every handler factory in :mod:`tempest_fastapi_sdk.api.handlers`
uses. Split out of that module, which re-exports every public name from
its own path; the logger keeps the ``tempest_fastapi_sdk.api.handlers``
name.
"""

from __future__ import annotations

import http
import inspect
import logging
import traceback
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Final

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from tempest_fastapi_sdk.api.redaction import (
    ExceptionRedactor,
)
from tempest_fastapi_sdk.core.redaction import RedactionFilter, RedactionPolicy
from tempest_fastapi_sdk.core.url_redaction import redact_request_url
from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.i18n import (
    VALIDATION_KEY_PREFIX,
    MessageCatalog,
)
from tempest_fastapi_sdk.exceptions.value_errors import ValidationValueError
from tempest_fastapi_sdk.flags.dependencies import failed_flag_gate

logger = logging.getLogger("tempest_fastapi_sdk.api.handlers")

_DEFAULT_LOGGER = logger
"""Where the handlers log when the caller names no logger.

Aliased so a ``logger`` parameter can shadow the module name inside a
factory without the closure below silently reading the wrong object.
"""

ServerErrorCallback = Callable[[Request, Exception], Awaitable[None]]
"""Async callable invoked after a 5xx response has been built.

Runs as a Starlette ``BackgroundTask``, so it never delays or alters the
response the client receives.
"""


def _localize_error(
    error: Mapping[str, Any],
    error_type: str,
    catalog: MessageCatalog,
    locale: str,
) -> str | None:
    """Localize one pydantic error, preferring the SDK's own code.

    Pydantic files everything a field validator raises under the single
    type ``value_error``, so the catalog had one key for all of them and
    the useful half of the message — the phrase the validator wrote —
    stayed in English inside the localized template. A
    :class:`~tempest_fastapi_sdk.exceptions.ValidationValueError` names a code, and
    the code is what gets resolved here.

    The fallback chain is what keeps a consumer's own validators working
    unchanged: an unknown code falls back to ``VALIDATION.value_error``,
    and a plain ``ValueError`` never leaves that path in the first
    place.

    Args:
        error (Mapping[str, Any]): One entry of ``exc.errors()``.
        error_type (str): The pydantic error type of that entry.
        catalog (MessageCatalog): The catalog to resolve against.
        locale (str): The negotiated locale.

    When the type's template exists but ``ctx`` lacks a param it names,
    the answer is the generic ``VALIDATION.INVALID_VALUE`` of the same
    locale, not pydantic's English ``msg``: the locale was supported, only
    the detail was missing.

    Returns:
        str | None: The localized message, or ``None`` when neither key
        is in the catalog — the caller then keeps pydantic's ``msg``.
    """
    context = error.get("ctx")
    params: Mapping[str, Any] | None = context
    inner = context.get("error") if isinstance(context, Mapping) else None
    if isinstance(inner, ValidationValueError):
        if inner.params:
            params = {**(context or {}), **inner.params}
        localized = catalog.resolve(
            f"{VALIDATION_KEY_PREFIX}{inner.code}",
            locale,
            params,
        )
        if localized is not None:
            return localized
    key = f"{VALIDATION_KEY_PREFIX}{error_type}"
    localized = catalog.resolve(key, locale, context)
    if localized is None and catalog.template(key, locale) is not None:
        return catalog.resolve(f"{VALIDATION_KEY_PREFIX}INVALID_VALUE", locale)
    return localized


def _notify_after_response(
    callback: ServerErrorCallback | None,
    request: Request,
    exc: Exception,
    log: logging.Logger,
) -> BackgroundTask | None:
    """Wrap ``callback`` so a failure inside it cannot escape.

    A raw ``BackgroundTask`` does deliver — measured on starlette 1.6.0,
    a task attached to the response of an ``Exception`` handler and of an
    ``HTTPException`` handler both run — but a callback that raises
    propagates up the ASGI stack, so the notifier's exception replaces
    the original one in whatever the server logs. Wrapping keeps the
    500 the client already received from turning into a worse 500 with
    no trace of the real cause.

    Args:
        callback (ServerErrorCallback | None): What to run, or ``None``
            to attach nothing.
        request (Request): The request that failed.
        exc (Exception): The exception being reported.
        log (logging.Logger): Where a failure inside the callback goes.

    Returns:
        BackgroundTask | None: The task to attach, or ``None`` when no
        callback was given.
    """
    if callback is None:
        return None

    async def _run() -> None:
        """Invoke the callback, logging and swallowing its failure."""
        try:
            await callback(request, exc)
        except Exception:
            log.exception(
                "on_server_error callback failed while reporting %s %s",
                request.method,
                redact_request_url(request.url.path),
            )

    return BackgroundTask(_run)


AppExceptionHandler = Callable[[Request, AppException], Awaitable[JSONResponse]]
"""Async callable resolving an :class:`AppException` to a JSON response."""

HTTPExceptionHandler = Callable[
    [Request, StarletteHTTPException],
    Awaitable[JSONResponse],
]
"""Async callable resolving a raw ``HTTPException`` to a JSON response."""

UnhandledExceptionHandler = Callable[[Request, Exception], Awaitable[JSONResponse]]
"""Async callable resolving any uncaught exception to a JSON response."""

ValidationExceptionHandler = Callable[
    [Request, RequestValidationError],
    Awaitable[JSONResponse],
]
"""Async callable resolving a request-validation failure to a response."""

_ErrorHandler = Callable[[Request, Any], Response | Awaitable[Response]]
"""Any exception handler Starlette accepts, sync or async."""


class _FlagGatedHandler:
    """Exception handler that lets a failing flag gate answer first.

    FastAPI decodes the body (and resolves earlier dependencies) before a
    :func:`~tempest_fastapi_sdk.flags.make_flag_dependency` gate runs, so
    malformed JSON answered ``422`` on a route whose flag was off and
    revealed it. Wrapping the ``HTTPException`` and
    ``RequestValidationError`` handlers re-checks the matched route's
    gates and renders the gate's error through the ``AppException``
    handler when one fails (#1005). Routes without gates cost one scope
    lookup and a walk of their dependency tree, only on the error path.
    """

    def __init__(
        self,
        inner: _ErrorHandler,
        app_handler: AppExceptionHandler,
    ) -> None:
        """Wrap ``inner``.

        Args:
            inner (_ErrorHandler): The handler that answers when no gate
                fails.
            app_handler (AppExceptionHandler): Renders a failing gate.
        """
        self.inner: _ErrorHandler = inner
        self.app_handler: AppExceptionHandler = app_handler

    async def __call__(self, request: Request, exc: Exception) -> Response:
        """Answer the failing gate's error, else delegate to ``inner``.

        Args:
            request (Request): The failed request.
            exc (Exception): The exception FastAPI raised.

        Returns:
            Response: The gate's error envelope, or ``inner``'s response.
        """
        gate_error = await failed_flag_gate(request)
        if gate_error is not None:
            return await self.app_handler(request, gate_error)
        inner = self.inner
        result: Response | Awaitable[Response]
        if inspect.iscoroutinefunction(inner) or inspect.iscoroutinefunction(
            type(inner).__call__,
        ):
            result = inner(request, exc)
        else:
            result = await run_in_threadpool(inner, request, exc)
        if inspect.isawaitable(result):
            return await result
        return result


VALIDATION_ERROR_CODE: str = "VALIDATION_ERROR"
"""The envelope ``code`` a request-validation failure answers with."""


_STATUS_ERROR_CODES: Final[Mapping[int, str]] = {
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    413: "FILE_TOO_LARGE",
    415: "INVALID_FILE_TYPE",
    422: "VALIDATION_ERROR",
    429: "TOO_MANY_REQUESTS",
}
"""Envelope ``code`` for a raw ``HTTPException`` of each status.

**Declared, not derived.** The SDK has several exception classes per
status — measured, thirteen carry a 401 code and four a 404 — so there is
no status the mapping could read a single code off. A status absent here
answers ``HTTP_<status>``, which keeps the response parseable by ``code``
even where the SDK never modelled the status. 400 and 405 are in that
group today: no :class:`AppException` subclass carries either.

Every code here is one the built-in catalog translates, which is what
makes localizing a generic ``detail`` possible.
"""


def _client_error_code(status_code: int) -> str:
    """Return the envelope ``code`` for a client-error status.

    Args:
        status_code (int): The HTTP status of the response.

    Returns:
        str: The declared code, or ``HTTP_<status>`` for a status the SDK
        does not model.
    """
    return _STATUS_ERROR_CODES.get(status_code, f"HTTP_{status_code}")


def _detail_is_the_framework_default(exc: StarletteHTTPException) -> bool:
    """Whether ``exc.detail`` is the status phrase rather than a message.

    Starlette fills ``detail`` with ``HTTPStatus(status_code).phrase``
    when the caller passes none, so the two cases are distinguishable:
    ``HTTPException(404, "no such order")`` carries a sentence a developer
    wrote, and ``HTTPException(404)`` carries ``"Not Found"``.

    Only the second may be replaced with a catalog message. Localizing the
    first would **destroy** the specific message — the more informative of
    the two — which is why this is not a blanket translation. Measured,
    FastAPI's own ``"Not authenticated"`` for a missing bearer token also
    falls in the first group and is preserved.

    Args:
        exc (StarletteHTTPException): The exception being answered.

    Returns:
        bool: ``True`` when ``detail`` is the framework's own phrase.
    """
    try:
        phrase = http.HTTPStatus(exc.status_code).phrase
    except ValueError:
        return False
    return str(exc.detail) == phrase


def _logged(
    exc: BaseException,
    redact_exception: ExceptionRedactor | None,
) -> BaseException:
    """Return what a 5xx log record carries in ``exc_info``.

    Args:
        exc (BaseException): The exception the handler caught.
        redact_exception (ExceptionRedactor | None): The configured
            redactor, or ``None`` to log ``exc`` as raised.

    Returns:
        BaseException: ``exc`` or the redactor's stand-in for it.
    """
    return exc if redact_exception is None else redact_exception(exc)


def _log_policies(log: logging.Logger) -> list[RedactionPolicy]:
    """Return the redaction policies of the handlers a logger reaches.

    Args:
        log (logging.Logger): The logger the 5xx record goes to.

    Returns:
        list[RedactionPolicy]: Each policy once, in handler order; the
        default policy alone when no handler has a ``RedactionFilter``.
    """
    policies: list[RedactionPolicy] = []
    current: logging.Logger | None = log
    while current is not None:
        for handler in current.handlers:
            for item in handler.filters:
                if isinstance(item, RedactionFilter) and item.policy not in policies:
                    policies.append(item.policy)
        current = current.parent if current.propagate else None
    return policies or [RedactionPolicy()]


def _traceback_for_response(
    exc: BaseException,
    redact_exception: ExceptionRedactor | None,
    log: logging.Logger,
) -> list[str]:
    """Render the traceback a 500 body carries, redacted as the log is.

    Args:
        exc (BaseException): The exception the handler caught.
        redact_exception (ExceptionRedactor | None): The configured
            redactor. ``None`` renders ``exc`` as raised, with no text
            policy either.
        log (logging.Logger): The logger whose handlers give the text
            policies.

    Returns:
        list[str]: The lines ``traceback.format_exception`` gives.
    """
    shown = _logged(exc, redact_exception)
    lines = traceback.format_exception(type(shown), shown, shown.__traceback__)
    if redact_exception is None:
        return lines
    for policy in _log_policies(log):
        lines = [policy.redact_text(line) for line in lines]
    return lines


__all__: list[str] = [
    "VALIDATION_ERROR_CODE",
    "AppExceptionHandler",
    "HTTPExceptionHandler",
    "ServerErrorCallback",
    "UnhandledExceptionHandler",
    "ValidationExceptionHandler",
]
