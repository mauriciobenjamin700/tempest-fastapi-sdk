"""Build the unhandled-error envelope inside the middleware stack."""

from __future__ import annotations

import sys
import weakref
from collections.abc import Awaitable, Callable
from typing import Final

from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares.body_size import _BODY_REJECTED_SCOPE_KEY

ErrorEnvelopeHandler = Callable[[Request, Exception], Awaitable[Response]]
"""Async ``(request, exc) -> Response`` that renders the 500 envelope."""

_ENVELOPED_FLAG: Final[str] = "__tempest_error_enveloped__"
"""Attribute set on an exception once its envelope was sent.

An attribute on the exception, not a key in ``scope``: a middleware may
hand a copied scope downstream, and the exception is the one object
``ServerErrorMiddleware`` is guaranteed to see. Weak references alone are
not an option, since built-in exceptions do not support them (measured on
CPython 3.12: ``ValueError``, ``KeyError``, ``OSError`` and ``Exception``
all raise ``TypeError`` on ``weakref.ref``).
"""

_ENVELOPED_FROZEN: Final[weakref.WeakSet[BaseException]] = weakref.WeakSet()
"""Enveloped exceptions that refuse :data:`_ENVELOPED_FLAG`.

An exception class may forbid new attributes — ``minio.error.S3Error``
raises ``AttributeError`` from ``__setattr__``. Such a class is defined in
Python, so its instances accept weak references, and the set forgets each
one when it is collected.
"""


def _mark_enveloped(exc: BaseException) -> None:
    """Record that ``exc`` already had its envelope sent.

    Tries the attribute first, which every built-in exception accepts, and
    falls back to :data:`_ENVELOPED_FROZEN` for a class that refuses it.
    Never raises: the caller re-raises ``exc`` right after, and an error
    here would replace it — the ASGI server would log the marking failure
    instead of the cause, and ``ServerErrorMiddleware`` would log and
    report the request a second time.

    Args:
        exc (BaseException): The exception just enveloped.
    """
    try:
        setattr(exc, _ENVELOPED_FLAG, True)
    except Exception:
        try:
            _ENVELOPED_FROZEN.add(exc)
        except TypeError:
            return


def _is_enveloped(exc: BaseException) -> bool:
    """Tell whether ``exc`` was marked by :func:`_mark_enveloped`.

    Args:
        exc (BaseException): The exception ``ServerErrorMiddleware`` got.

    Returns:
        bool: ``True`` when its envelope was already sent.
    """
    if getattr(exc, _ENVELOPED_FLAG, False) is True:
        return True
    try:
        return exc in _ENVELOPED_FROZEN
    except TypeError:
        return False


def _skip_enveloped(handler: ErrorEnvelopeHandler) -> ErrorEnvelopeHandler:
    """Wrap ``handler`` so it ignores an exception already enveloped.

    ``ServerErrorMiddleware`` calls its handler for every exception that
    reaches it, **even when a response already started**, and only skips
    sending what the handler returns. Registered bare, the handler would
    log the failure and fire ``on_server_error`` a second time for every
    500 :class:`ErrorEnvelopeMiddleware` answered.

    Args:
        handler (ErrorEnvelopeHandler): The handler to guard.

    Returns:
        ErrorEnvelopeHandler: A handler that returns an empty ``500``
        without calling ``handler`` for an enveloped exception; that
        response is never sent, because the envelope already was.
    """

    async def _guarded(request: Request, exc: Exception) -> Response:
        if _is_enveloped(exc):
            return Response(status_code=500)
        return await handler(request, exc)

    return _guarded


def _record_on_current_span(exc: Exception) -> None:
    """Record ``exc`` on the active OpenTelemetry span, when there is one.

    Without :func:`~tempest_fastapi_sdk.register_exception_handlers` the
    exception reaches the ``FastAPIInstrumentor`` middleware, which adds an
    ``exception`` event (type, message, stacktrace) to the request span and
    sets it to ``ERROR``. With them, :class:`ErrorEnvelopeMiddleware`
    answers first and the instrumentor never sees it: the span still ends
    ``ERROR`` (from the 500 status) but without the event (#994). This puts
    back what the instrumentor would have written, with the same status
    description, ``"<ExceptionType>: <message>"``.

    ``opentelemetry.trace`` is looked up in :data:`sys.modules` instead of
    imported: a process without OpenTelemetry, or one that never imported
    it, has no span to record on and pays one dictionary lookup. A span
    that is not recording (no SDK configured, sampled out) is left alone.

    Args:
        exc (Exception): The exception the envelope answers.
    """
    trace_mod = sys.modules.get("opentelemetry.trace")
    if trace_mod is None:
        return
    span = trace_mod.get_current_span()
    if not span.is_recording():
        return
    span.record_exception(exc)
    span.set_status(
        trace_mod.Status(
            trace_mod.StatusCode.ERROR,
            description=f"{type(exc).__name__}: {exc}",
        )
    )


class ErrorEnvelopeMiddleware:
    """Answer an unhandled exception from inside the user middleware stack.

    Starlette runs the handler registered for :class:`Exception` inside
    ``ServerErrorMiddleware``, the outermost layer of the stack, so the
    response it builds never passes back through ``CORSMiddleware``,
    ``RequestIDMiddleware`` or any other middleware the application
    added. The browser then discards the 500 for lack of
    ``Access-Control-Allow-Origin`` and ``fetch`` rejects with
    ``TypeError: Failed to fetch``: no status, no ``code``, no
    ``X-Request-ID`` to correlate with the server log.

    This layer catches the exception below every user middleware and
    sends the envelope from there, so each of them decorates the 500 as
    it decorates a 200. It never decides CORS itself: an origin outside
    the allow-list still gets no header, because ``CORSMiddleware`` is
    still the one answering that question.

    After sending the envelope the exception is **not** re-raised by
    default: the handler already logged it and reported it to
    ``on_server_error``, so the request ends there. Re-raising (what
    ``ServerErrorMiddleware`` does) makes the ASGI server log the same
    traceback a second time and, under uvicorn, close the keep-alive
    connection, because the app raised after its response started; in a
    burst of 500s every failing request then costs a second traceback and
    a new TCP (and TLS, behind a proxy) handshake. Pass
    ``reraise=True`` for the old contract, e.g. so a ``TestClient`` built
    with the default ``raise_server_exceptions=True`` raises the exception
    in a test. When it re-raises, ``ServerErrorMiddleware`` sees a response
    already started and does not answer a second time. It still calls its
    handler, though, so the exception is flagged first and the handler
    that :func:`~tempest_fastapi_sdk.register_exception_handlers` leaves
    there skips it: each 500 is logged and reported to
    ``on_server_error`` once.

    When the failure happens after the response already started (a
    stream that breaks mid-body), the status is already on the wire and a
    second response cannot be sent. The handler still runs, so the
    failure is logged, and the ``background`` task of the response it
    builds runs here — that is where
    :func:`~tempest_fastapi_sdk.register_exception_handlers` attaches
    ``on_server_error``, and a response that is never sent never runs its
    background. The exception is then flagged and re-raised **whatever**
    ``reraise`` says: the body on the wire is truncated, and only an
    exception makes the server drop the connection instead of letting the
    client take a partial body as complete. Before this,
    measured, a broken stream was logged but never reached
    ``on_server_error``.

    Before sending the envelope the exception is recorded on the active
    OpenTelemetry span (``record_exception`` + ``ERROR`` status), because
    the instrumentor's own middleware never sees it (#994). Not when the
    response already started: that exception is re-raised and reaches the
    instrumentor, which records it itself.

    A ``ClientDisconnect`` raised after
    :class:`~tempest_fastapi_sdk.api.BodySizeLimitMiddleware` already answered
    ``413`` is passed through untouched — no handler, no log, no
    ``on_server_error`` — for that middleware to drop: the request was
    answered, and the disconnect is how the middleware ended the body
    (#973).

    :func:`~tempest_fastapi_sdk.register_exception_handlers` installs this
    layer itself, as the innermost user middleware, so its position does
    not depend on the order of the ``add_middleware`` / ``apply_cors``
    calls around it.

    Args:
        app (ASGIApp): The downstream ASGI application.
        handler (ErrorEnvelopeHandler): Renders the envelope for the
            exception; normally the callable built by
            :func:`~tempest_fastapi_sdk.api.make_unhandled_exception_handler`.
        reraise (bool): Re-raise the exception after the envelope was
            sent. Defaults to ``False``.
    """

    def __init__(
        self,
        app: ASGIApp,
        handler: ErrorEnvelopeHandler,
        *,
        reraise: bool = False,
    ) -> None:
        """Wrap ``app`` with the envelope handler.

        Args:
            app (ASGIApp): The downstream ASGI application.
            handler (ErrorEnvelopeHandler): Renders the envelope.
            reraise (bool): Re-raise after the envelope was sent.
        """
        self.app: ASGIApp = app
        self.handler: ErrorEnvelopeHandler = handler
        self.reraise: bool = reraise

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the downstream app and envelope an exception it leaks.

        Args:
            scope (Scope): The ASGI connection scope.
            receive (Receive): The ASGI receive channel.
            send (Send): The ASGI send channel.

        Raises:
            Exception: The exception the downstream app raised, after the
                envelope was sent when ``reraise`` is on — and always when
                the response had already started, after the handler logged
                it and its background task ran.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started: bool = False

        async def _send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception as exc:
            if isinstance(exc, ClientDisconnect) and scope.get(
                _BODY_REJECTED_SCOPE_KEY
            ):
                raise
            response = await self.handler(Request(scope, receive), exc)
            if started:
                if response.background is not None:
                    await response.background()
                _mark_enveloped(exc)
                raise
            _record_on_current_span(exc)
            await response(scope, receive, send)
            if self.reraise:
                _mark_enveloped(exc)
                raise


__all__: list[str] = [
    "ErrorEnvelopeHandler",
    "ErrorEnvelopeMiddleware",
]
