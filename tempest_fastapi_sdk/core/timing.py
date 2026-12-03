"""Per-layer execution timing, structured logging, and optional OpenTelemetry spans.

This module provides lightweight, opt-in instrumentation for the architectural
layers of a Tempest service (router, controller, service, repository, or any
custom boundary):

* :func:`timed` wraps a single synchronous or asynchronous function or method,
  measuring wall-clock duration with :func:`time.perf_counter`, emitting a
  structured log record with ``layer``, ``op``, ``duration_ms``, and
  ``outcome`` (``"ok"`` or ``"error"``), accumulating the elapsed time into
  the active per-request timing map, and opening an OpenTelemetry child span
  when the ``[otel]`` extra is installed.
* :func:`instrument_layer` is a class decorator that applies :func:`timed` to
  every public method of a class (async methods by default, with optional sync
  coverage) — including CRUD methods inherited from
  :class:`~tempest_fastapi_sdk.controllers.base.BaseController`,
  :class:`~tempest_fastapi_sdk.services.base.BaseService`, and
  :class:`~tempest_fastapi_sdk.db.repository.BaseRepository` — without
  mutating base classes, breaking descriptors, or double-wrapping methods
  already decorated with :func:`timed`.
* :func:`start_layer_timings`, :func:`record_layer_timing`,
  :func:`get_layer_timings`, and :func:`clear_layer_timings` manage the
  per-request :class:`~contextvars.ContextVar` accumulator bound by
  :class:`~tempest_fastapi_sdk.api.middlewares.access_log.AccessLogMiddleware`
  so the request's access log line carries a ``layers`` summary.

OpenTelemetry is completely optional: without the ``[otel]`` extra, span
creation degrades to a zero-overhead no-op while structured timing logs and
per-request layer aggregation continue to work normally.
"""

from __future__ import annotations

import functools
import inspect
import logging
import time
from collections.abc import Callable, Iterable
from contextvars import ContextVar, Token
from typing import Any, Final, TypeVar, cast

DEFAULT_TIMING_LOGGER: Final[str] = "tempest.timing"
"""Default logger name used by :func:`timed` and :func:`instrument_layer`."""

_TRACER_NAME: Final[str] = "tempest.timing"
_TIMED_MARKER: Final[str] = "__tempest_timed__"

F = TypeVar("F", bound=Callable[..., object])
ClsT = TypeVar("ClsT", bound=type[object])

layer_timings_ctx: ContextVar[dict[str, float] | None] = ContextVar(
    "tempest_layer_timings",
    default=None,
)
"""Per-request mapping from layer name to accumulated wall-clock milliseconds.

Bound per request by
:class:`~tempest_fastapi_sdk.api.middlewares.access_log.AccessLogMiddleware`
via :func:`start_layer_timings` and populated by :func:`timed` /
:func:`record_layer_timing`. ``None`` outside an active timing scope.
"""


def start_layer_timings() -> Token[dict[str, float] | None]:
    """Bind a fresh per-request layer timing accumulator for the current context.

    Returns:
        Token[dict[str, float] | None]: A token to pass to
        :func:`clear_layer_timings` in a ``finally`` block.
    """
    return layer_timings_ctx.set({})


def clear_layer_timings(token: Token[dict[str, float] | None]) -> None:
    """Restore the previous layer timing accumulator using ``token``.

    Args:
        token (Token[dict[str, float] | None]): The token returned by
            :func:`start_layer_timings`.
    """
    layer_timings_ctx.reset(token)


def get_layer_timings() -> dict[str, float] | None:
    """Return a snapshot of the active layer timing accumulator.

    Returns:
        dict[str, float] | None: A shallow copy mapping each recorded layer
        name to its accumulated duration in milliseconds, or ``None`` when no
        accumulator is bound in the current async context.
    """
    current = layer_timings_ctx.get()
    if current is None:
        return None
    return dict(current)


def record_layer_timing(layer: str, duration_ms: float) -> None:
    """Add ``duration_ms`` to ``layer`` in the active request accumulator.

    Does nothing when no accumulator is bound (outside a request, or when
    ``AccessLogMiddleware`` was not built with ``include_layer_timings=True``).

    Args:
        layer (str): Architectural layer name (e.g. ``"controller"``,
            ``"service"``, ``"repository"``).
        duration_ms (float): Elapsed wall-clock time in milliseconds to add.
    """
    current = layer_timings_ctx.get()
    if current is None:
        return
    current[layer] = current.get(layer, 0.0) + duration_ms


def _otel_trace() -> Any | None:
    """Return ``opentelemetry.trace``, or ``None`` when ``[otel]`` is absent.

    Returns:
        Any | None: The ``opentelemetry.trace`` module when installed,
        otherwise ``None`` so callers degrade to a no-op.
    """
    try:
        from opentelemetry import trace
    except ImportError:
        return None
    return trace


def _validate_timing_args(layer: str, threshold_ms: float) -> str:
    """Validate common timing decorator arguments.

    Args:
        layer (str): Layer label supplied by the caller.
        threshold_ms (float): Minimum duration in milliseconds before
            logging successful calls.

    Returns:
        str: Trimmed, non-empty layer label.

    Raises:
        ValueError: When ``layer`` is blank or ``threshold_ms`` is negative.
    """
    cleaned = layer.strip()
    if not cleaned:
        raise ValueError("layer must be a non-empty string")
    if threshold_ms < 0:
        raise ValueError("threshold_ms must be >= 0")
    return cleaned


def _emit_timing_record(
    logger: logging.Logger,
    *,
    layer: str,
    op: str,
    elapsed_ms: float,
    outcome: str,
    error_name: str | None,
    threshold_ms: float,
    level: int,
    error_level: int,
) -> None:
    """Record timing into the context accumulator and emit the log record.

    Errors are always logged regardless of ``threshold_ms`` so failing calls
    are never dropped silently. The per-request accumulator always records
    the elapsed duration even when an individual fast call stays below
    ``threshold_ms``, keeping the access-log summary accurate.

    Args:
        logger (logging.Logger): Target logger for the timing event.
        layer (str): Architectural layer name.
        op (str): Logical operation name.
        elapsed_ms (float): Wall-clock duration in milliseconds.
        outcome (str): ``"ok"`` or ``"error"``.
        error_name (str | None): Exception class name when ``outcome`` is
            ``"error"``, otherwise ``None``.
        threshold_ms (float): Minimum duration in milliseconds for logging
            successful calls.
        level (int): Log level for successful calls meeting the threshold.
        error_level (int): Log level for failed calls.
    """
    record_layer_timing(layer, elapsed_ms)

    is_error = outcome == "error"
    if not is_error and elapsed_ms < threshold_ms:
        return

    rounded_ms = round(elapsed_ms, 3)
    fields: dict[str, object] = {
        "layer": layer,
        "op": op,
        "duration_ms": rounded_ms,
        "outcome": outcome,
    }
    if error_name is not None:
        fields["error"] = error_name

    logger.log(
        error_level if is_error else level,
        "%s.%s %s %.1fms",
        layer,
        op,
        outcome,
        elapsed_ms,
        extra=fields,
    )


def _record_span_error(trace_mod: Any, span: Any, exc: BaseException) -> None:
    """Attach exception details and error status to an active OpenTelemetry span.

    The span is opened with ``record_exception=False``, so this is the only
    place the ``exception`` event is written: one event per failure, not two.

    Args:
        trace_mod (Any): The ``opentelemetry.trace`` module.
        span (Any): Active span object.
        exc (BaseException): Exception raised by the wrapped callable.
    """
    span.record_exception(exc)
    span.set_status(trace_mod.Status(trace_mod.StatusCode.ERROR, str(exc)))


def timed(
    layer: str,
    op: str | None = None,
    *,
    threshold_ms: float = 0.0,
    level: int = logging.INFO,
    error_level: int = logging.ERROR,
    logger_name: str = DEFAULT_TIMING_LOGGER,
) -> Callable[[F], F]:
    """Time a synchronous or asynchronous function and emit structured telemetry.

    On every invocation, the wrapper:

    1. Opens an OpenTelemetry span named ``"<layer>.<op>"`` with attributes
       ``tempest.layer`` and ``tempest.op`` when the ``[otel]`` extra is
       installed (zero-overhead no-op otherwise).
    2. Measures wall-clock duration using :func:`time.perf_counter`.
    3. Adds the duration to the active per-request accumulator (if any) via
       :func:`record_layer_timing`.
    4. Emits a structured log record carrying ``layer``, ``op``,
       ``duration_ms``, and ``outcome`` (``"ok"`` or ``"error"``, plus
       ``error`` on failure). Under
       :class:`~tempest_fastapi_sdk.core.logging.JSONFormatter`, the active
       ``request_id``, ``trace_id``, and ``span_id`` are attached
       automatically because the log record is emitted before the span exits.

    Args:
        layer (str): Architectural layer name (e.g. ``"controller"``,
            ``"service"``, ``"repository"``, ``"external"``).
        op (str | None): Operation identifier. Defaults to the wrapped
            callable's ``__qualname__``.
        threshold_ms (float): Minimum duration in milliseconds before a
            successful call emits a log line. Defaults to ``0.0`` (log every
            call). Failing calls are always logged regardless of threshold.
        level (int): Logging level for successful calls. Defaults to
            :data:`logging.INFO`.
        error_level (int): Logging level for failed calls. Defaults to
            :data:`logging.ERROR`.
        logger_name (str): Logger name receiving timing records. Defaults to
            :data:`DEFAULT_TIMING_LOGGER` (``"tempest.timing"``).

    Returns:
        Callable[[F], F]: Decorator preserving the wrapped callable's exact
        static type signature.

    Raises:
        ValueError: When ``layer`` is empty or ``threshold_ms`` is negative.
    """
    cleaned_layer = _validate_timing_args(layer, threshold_ms)

    def _decorator(func: F) -> F:
        resolved_op = (
            op if op is not None else getattr(func, "__qualname__", func.__name__)
        )
        target_logger = logging.getLogger(logger_name)
        span_name = f"{cleaned_layer}.{resolved_op}"
        span_attrs = {
            "tempest.layer": cleaned_layer,
            "tempest.op": resolved_op,
        }

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
                trace_mod = _otel_trace()
                started = time.perf_counter()
                outcome = "ok"
                error_name: str | None = None
                if trace_mod is None:
                    try:
                        return await func(*args, **kwargs)
                    except BaseException as exc:
                        outcome = "error"
                        error_name = type(exc).__name__
                        raise
                    finally:
                        elapsed_ms = (time.perf_counter() - started) * 1000.0
                        _emit_timing_record(
                            target_logger,
                            layer=cleaned_layer,
                            op=resolved_op,
                            elapsed_ms=elapsed_ms,
                            outcome=outcome,
                            error_name=error_name,
                            threshold_ms=threshold_ms,
                            level=level,
                            error_level=error_level,
                        )

                tracer = trace_mod.get_tracer(_TRACER_NAME)
                with tracer.start_as_current_span(
                    span_name,
                    attributes=span_attrs,
                    record_exception=False,
                ) as span:
                    try:
                        return await func(*args, **kwargs)
                    except BaseException as exc:
                        outcome = "error"
                        error_name = type(exc).__name__
                        _record_span_error(trace_mod, span, exc)
                        raise
                    finally:
                        elapsed_ms = (time.perf_counter() - started) * 1000.0
                        _emit_timing_record(
                            target_logger,
                            layer=cleaned_layer,
                            op=resolved_op,
                            elapsed_ms=elapsed_ms,
                            outcome=outcome,
                            error_name=error_name,
                            threshold_ms=threshold_ms,
                            level=level,
                            error_level=error_level,
                        )

            setattr(_async_wrapper, _TIMED_MARKER, True)
            return cast(F, _async_wrapper)

        @functools.wraps(func)
        def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            trace_mod = _otel_trace()
            started = time.perf_counter()
            outcome = "ok"
            error_name: str | None = None
            if trace_mod is None:
                try:
                    return func(*args, **kwargs)
                except BaseException as exc:
                    outcome = "error"
                    error_name = type(exc).__name__
                    raise
                finally:
                    elapsed_ms = (time.perf_counter() - started) * 1000.0
                    _emit_timing_record(
                        target_logger,
                        layer=cleaned_layer,
                        op=resolved_op,
                        elapsed_ms=elapsed_ms,
                        outcome=outcome,
                        error_name=error_name,
                        threshold_ms=threshold_ms,
                        level=level,
                        error_level=error_level,
                    )

            tracer = trace_mod.get_tracer(_TRACER_NAME)
            with tracer.start_as_current_span(
                span_name,
                attributes=span_attrs,
                record_exception=False,
            ) as span:
                try:
                    return func(*args, **kwargs)
                except BaseException as exc:
                    outcome = "error"
                    error_name = type(exc).__name__
                    _record_span_error(trace_mod, span, exc)
                    raise
                finally:
                    elapsed_ms = (time.perf_counter() - started) * 1000.0
                    _emit_timing_record(
                        target_logger,
                        layer=cleaned_layer,
                        op=resolved_op,
                        elapsed_ms=elapsed_ms,
                        outcome=outcome,
                        error_name=error_name,
                        threshold_ms=threshold_ms,
                        level=level,
                        error_level=error_level,
                    )

        setattr(_sync_wrapper, _TIMED_MARKER, True)
        return cast(F, _sync_wrapper)

    return _decorator


def _should_wrap_function(fn: object, *, include_sync: bool) -> bool:
    """Decide whether a raw function object should be wrapped by ``instrument_layer``.

    Skips non-functions, already-timed callables (preventing double-wrapping),
    generator functions (whose body does not run on call), and synchronous
    functions unless ``include_sync=True``.

    Args:
        fn (object): Candidate function extracted from a class dictionary or
            ``classmethod`` / ``staticmethod`` descriptor.
        include_sync (bool): Whether synchronous functions are eligible.

    Returns:
        bool: ``True`` when ``fn`` should be wrapped with :func:`timed`.
    """
    if not inspect.isfunction(fn):
        return False
    if getattr(fn, _TIMED_MARKER, False):
        return False
    if inspect.isasyncgenfunction(fn) or inspect.isgeneratorfunction(fn):
        return False
    if inspect.iscoroutinefunction(fn):
        return True
    return include_sync


def instrument_layer(
    layer: str,
    *,
    threshold_ms: float = 0.0,
    level: int = logging.INFO,
    error_level: int = logging.ERROR,
    logger_name: str = DEFAULT_TIMING_LOGGER,
    include_sync: bool = False,
    exclude: Iterable[str] = (),
) -> Callable[[ClsT], ClsT]:
    """Class decorator applying :func:`timed` to public methods of a layer class.

    Walks ``cls.__mro__`` so both methods declared directly on ``cls`` and
    public CRUD methods inherited from
    :class:`~tempest_fastapi_sdk.controllers.base.BaseController`,
    :class:`~tempest_fastapi_sdk.services.base.BaseService`, or
    :class:`~tempest_fastapi_sdk.db.repository.BaseRepository` are timed
    under ``op="<ClassName>.<method>"``. Base classes are never mutated.

    Safety guarantees:

    * Private and dunder attributes (leading ``_``) are skipped.
    * Methods already decorated with :func:`timed` keep their explicit
      configuration and are never double-wrapped.
    * ``@property`` and non-function descriptors (such as ``cached_property``
      or SQLAlchemy column descriptors) are left untouched.
    * ``@classmethod`` and ``@staticmethod`` wrappers are preserved after
      timing their underlying function.
    * Generator and async-generator functions are skipped so lazy iteration
      semantics are never altered.

    Args:
        layer (str): Architectural layer name (e.g. ``"controller"``,
            ``"service"``, ``"repository"``).
        threshold_ms (float): Minimum duration in milliseconds before a
            successful call emits a log line. Defaults to ``0.0``.
        level (int): Logging level for successful calls. Defaults to
            :data:`logging.INFO`.
        error_level (int): Logging level for failed calls. Defaults to
            :data:`logging.ERROR`.
        logger_name (str): Logger name receiving timing records. Defaults to
            :data:`DEFAULT_TIMING_LOGGER`.
        include_sync (bool): When ``False`` (default), only ``async def``
            public methods are wrapped — avoiding noise on lightweight sync
            helpers such as ``BaseRepository.map_to_response``. Set ``True``
            to instrument synchronous public methods too.
        exclude (Iterable[str]): Method names to skip explicitly.

    Returns:
        Callable[[ClsT], ClsT]: Class decorator returning the instrumented
        class with its static type preserved.

    Raises:
        ValueError: When ``layer`` is empty or ``threshold_ms`` is negative.
    """
    cleaned_layer = _validate_timing_args(layer, threshold_ms)
    excluded = frozenset(exclude)

    def _decorator(cls: ClsT) -> ClsT:
        seen: set[str] = set()
        for base in cls.__mro__:
            if base is object:
                continue
            for name, raw in base.__dict__.items():
                if name in seen:
                    continue
                seen.add(name)
                if name.startswith("_") or name in excluded:
                    continue
                if isinstance(raw, property):
                    continue

                op_name = f"{cls.__name__}.{name}"
                wrapper_factory = timed(
                    cleaned_layer,
                    op=op_name,
                    threshold_ms=threshold_ms,
                    level=level,
                    error_level=error_level,
                    logger_name=logger_name,
                )

                if isinstance(raw, classmethod):
                    fn = raw.__func__
                    if _should_wrap_function(fn, include_sync=include_sync):
                        setattr(cls, name, classmethod(wrapper_factory(fn)))
                elif isinstance(raw, staticmethod):
                    fn = raw.__func__
                    if _should_wrap_function(fn, include_sync=include_sync):
                        setattr(cls, name, staticmethod(wrapper_factory(fn)))
                elif _should_wrap_function(raw, include_sync=include_sync):
                    setattr(cls, name, wrapper_factory(raw))
        return cls

    return _decorator


__all__: list[str] = [
    "DEFAULT_TIMING_LOGGER",
    "clear_layer_timings",
    "get_layer_timings",
    "instrument_layer",
    "layer_timings_ctx",
    "record_layer_timing",
    "start_layer_timings",
    "timed",
]
