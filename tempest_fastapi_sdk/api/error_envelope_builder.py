"""Let a service shape the error body the SDK handlers answer.

The handlers answer a fixed ``{"detail", "code", "details"}`` body (plus
``field`` when an exception names one). A service whose clients already
parse another envelope — ``{code, title, detail, meta, has_error}``, say,
shipped in a mobile app — could not adopt the handlers without breaking
those clients. :data:`ErrorEnvelopeBuilder` receives everything the
handler resolved (:class:`ErrorEnvelopeContext`) and returns the body;
status code and headers stay the handler's.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder

from tempest_fastapi_sdk.core.url_redaction import redact_request_url


@dataclass(frozen=True, slots=True, kw_only=True)
class ErrorEnvelopeContext:
    """Everything a handler resolved about one error, before rendering.

    Attributes:
        status_code (int): The HTTP status the response carries.
        code (str): The machine-readable error code (``NOT_FOUND``,
            ``VALIDATION_ERROR``, ``INTERNAL_SERVER_ERROR``,
            ``HTTP_405``...), the same value the SDK envelope puts in
            ``code``.
        detail (str): The human-readable message, already localized when
            a catalog is configured.
        details (dict[str, Any]): The structured context the SDK envelope
            puts in ``details``: ``AppException.details``, the
            ``errors`` list of a 422, or the ``request_id`` of a 5xx.
        field (str | None): The input an :class:`AppException` blames,
            or ``None``.
        request (Request): The request being answered.
        request_id (str | None): The request id from the contextvar or the
            ``X-Request-ID`` header, when there is one.
        exception (Exception): The exception being answered.
    """

    status_code: int
    code: str
    detail: str
    details: dict[str, Any]
    field: str | None
    request: Request
    request_id: str | None
    exception: Exception


ErrorEnvelopeBuilder = Callable[[ErrorEnvelopeContext], Mapping[str, object]]
"""Callable turning an :class:`ErrorEnvelopeContext` into the response body.

Passed as ``envelope_builder=`` to
:func:`~tempest_fastapi_sdk.register_exception_handlers`. The returned
mapping goes through ``jsonable_encoder``, so ``UUID`` and ``datetime``
values serialize. It must not raise: a builder that does is logged and the
response falls back to the SDK envelope, with the same status.
"""


def _render_envelope(
    builder: ErrorEnvelopeBuilder,
    context: ErrorEnvelopeContext,
    *,
    fallback: Mapping[str, object],
    log: logging.Logger,
) -> object:
    """Return the body ``builder`` produces, or ``fallback`` when it raises.

    Falling back instead of propagating is deliberate: an exception raised
    inside an exception handler escapes to the catch-all, which calls the
    same builder again, and the client ends up with a ``500`` and an empty
    body in place of the 404 it was owed (measured on starlette 1.x). The SDK
    envelope keeps the right status and a parseable body.

    Args:
        builder (ErrorEnvelopeBuilder): The service's builder.
        context (ErrorEnvelopeContext): What the handler resolved.
        fallback (Mapping[str, object]): The SDK envelope for the same
            error.
        log (logging.Logger): Where a builder failure is logged.

    Returns:
        object: A JSON-compatible body.
    """
    try:
        built = builder(context)
        encoded: object = jsonable_encoder(dict(built))
    except Exception:
        log.exception(
            "envelope_builder failed for %s %s (%s); answering the SDK envelope",
            context.request.method,
            redact_request_url(context.request.url.path),
            context.code,
        )
        return fallback
    return encoded


__all__: list[str] = [
    "ErrorEnvelopeBuilder",
    "ErrorEnvelopeContext",
]
