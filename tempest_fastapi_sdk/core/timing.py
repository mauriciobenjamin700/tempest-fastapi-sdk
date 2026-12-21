"""Per-layer execution timing, structured logging, and optional OpenTelemetry spans.

This module provides lightweight, opt-in instrumentation for the architectural
layers of a Tempest service (router, controller, service, repository, or any
custom boundary):

* :func:`timed` wraps a single synchronous or asynchronous function or method
  (or, as a ``with`` / ``async with`` context manager, a block),
  measuring wall-clock duration with :func:`time.perf_counter`, emitting a
  structured log record with ``layer``, ``op``, ``duration_ms``, and
  ``outcome`` (``"ok"`` or ``"error"``), accumulating the elapsed time into
  the active per-request timing map, opening an OpenTelemetry child span
  when the ``[otel]`` extra is installed, and recording into an optional
  :class:`~tempest_fastapi_sdk.metrics.MetricSink`.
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
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Any, Final, Self, TypeVar, cast

from tempest_fastapi_sdk.metrics.sink import (
    MetricOutcomeEnum,
    MetricSink,
    outcome_for_exception,
    report_sink_failure,
)

if TYPE_CHECKING:
    from pydantic import JsonValue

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


@dataclass
class _ActiveTiming:
    """State of one ``with``/``async with`` entry of a :class:`TimedOperation`.

    Attributes:
        op (str): The resolved operation name.
        started (float): :func:`time.perf_counter` reading at entry.
        trace_mod (Any | None): ``opentelemetry.trace`` when installed.
        span_cm (Any | None): The span context manager, exited on leave.
        span (Any | None): The active span.
    """

    op: str
    started: float
    trace_mod: Any | None = None
    span_cm: Any | None = None
    span: Any | None = None


class TimedOperation:
    """What :func:`timed` returns: a decorator and a sync/async context manager.

    Applied to a function it behaves exactly as :func:`timed` always did.
    Entered with ``with`` or ``async with`` it times the block instead, with
    the same span, accumulator, and log record, and the same sink call.

    One instance times one block at a time: entering it again before it
    exits raises :class:`RuntimeError`. Build a new one per block, as
    ``with timed(...):`` does. After the block exits, :attr:`elapsed_ms` and
    :attr:`outcome` hold its measurement.

    Attributes:
        layer (str): The layer label.
        op (str | None): The operation name given to :func:`timed`.
        sink (MetricSink | None): Where each measurement is recorded.
        labels (dict[str, str]): Labels passed to the sink.
        exemplar (dict[str, JsonValue]): Exemplar passed to the sink;
            assign keys inside the block to attach values only known there.
        elapsed_ms (float | None): Duration of the last block, in
            milliseconds; ``None`` until a block exits.
        outcome (MetricOutcomeEnum | None): How the last block ended;
            ``None`` until a block exits.
    """

    def __init__(
        self,
        layer: str,
        op: str | None,
        *,
        threshold_ms: float,
        level: int,
        error_level: int,
        logger_name: str,
        sink: MetricSink | None,
        labels: Mapping[str, str] | None,
        exemplar: Mapping[str, JsonValue] | None,
    ) -> None:
        """Validate and store the configuration (see :func:`timed`).

        Args:
            layer (str): Architectural layer name.
            op (str | None): Operation name; required for the context
                manager form.
            threshold_ms (float): Minimum duration before a successful call
                is logged.
            level (int): Log level for successful calls.
            error_level (int): Log level for failed calls.
            logger_name (str): Logger receiving timing records.
            sink (MetricSink | None): Where measurements are recorded.
            labels (Mapping[str, str] | None): Labels passed to the sink.
            exemplar (Mapping[str, JsonValue] | None): Exemplar passed to the
                sink.

        Raises:
            ValueError: When ``layer`` is empty or ``threshold_ms`` is
                negative.
        """
        self.layer: str = _validate_timing_args(layer, threshold_ms)
        self.op: str | None = op
        self.sink: MetricSink | None = sink
        self.labels: dict[str, str] = dict(labels or {})
        self.exemplar: dict[str, JsonValue] = dict(exemplar or {})
        self.elapsed_ms: float | None = None
        self.outcome: MetricOutcomeEnum | None = None
        self._threshold_ms: float = threshold_ms
        self._level: int = level
        self._error_level: int = error_level
        self._logger: logging.Logger = logging.getLogger(logger_name)
        self._active: _ActiveTiming | None = None

    def _finish(self, op: str, elapsed_ms: float, error: BaseException | None) -> None:
        """Record one measurement: accumulator, log record, and sink.

        A sink that raises is logged by
        :func:`~tempest_fastapi_sdk.metrics.report_sink_failure` and never
        reaches the measured code. The sink receives every measurement,
        whatever ``threshold_ms`` says: the threshold only gates the log.

        Args:
            op (str): The resolved operation name.
            elapsed_ms (float): Wall-clock duration in milliseconds.
            error (BaseException | None): What the operation raised, if
                anything.
        """
        _emit_timing_record(
            self._logger,
            layer=self.layer,
            op=op,
            elapsed_ms=elapsed_ms,
            outcome="ok" if error is None else "error",
            error_name=None if error is None else type(error).__name__,
            threshold_ms=self._threshold_ms,
            level=self._level,
            error_level=self._error_level,
        )
        sink = self.sink
        if sink is None:
            return
        try:
            sink.record(
                f"{self.layer}.{op}",
                elapsed_ms,
                outcome=outcome_for_exception(error).value,
                labels=self.labels or None,
                exemplar=self.exemplar or None,
            )
        except Exception:
            report_sink_failure(sink)

    def __call__(self, func: F) -> F:
        """Wrap ``func`` so every call is timed.

        Args:
            func (F): A sync or async callable.

        Returns:
            F: The wrapper, with ``func``'s exact static type.
        """
        resolved_op = (
            self.op
            if self.op is not None
            else getattr(func, "__qualname__", func.__name__)
        )
        span_name = f"{self.layer}.{resolved_op}"
        span_attrs = {
            "tempest.layer": self.layer,
            "tempest.op": resolved_op,
        }
        finish = self._finish

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
                trace_mod = _otel_trace()
                started = time.perf_counter()
                error: BaseException | None = None
                if trace_mod is None:
                    try:
                        return await func(*args, **kwargs)
                    except BaseException as exc:
                        error = exc
                        raise
                    finally:
                        finish(
                            resolved_op,
                            (time.perf_counter() - started) * 1000.0,
                            error,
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
                        error = exc
                        _record_span_error(trace_mod, span, exc)
                        raise
                    finally:
                        finish(
                            resolved_op,
                            (time.perf_counter() - started) * 1000.0,
                            error,
                        )

            setattr(_async_wrapper, _TIMED_MARKER, True)
            return cast(F, _async_wrapper)

        @functools.wraps(func)
        def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            trace_mod = _otel_trace()
            started = time.perf_counter()
            error: BaseException | None = None
            if trace_mod is None:
                try:
                    return func(*args, **kwargs)
                except BaseException as exc:
                    error = exc
                    raise
                finally:
                    finish(
                        resolved_op,
                        (time.perf_counter() - started) * 1000.0,
                        error,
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
                    error = exc
                    _record_span_error(trace_mod, span, exc)
                    raise
                finally:
                    finish(
                        resolved_op,
                        (time.perf_counter() - started) * 1000.0,
                        error,
                    )

        setattr(_sync_wrapper, _TIMED_MARKER, True)
        return cast(F, _sync_wrapper)

    def _enter(self) -> Self:
        """Start timing a block: open the span (when ``[otel]`` is present).

        Returns:
            Self: This instance, bound by ``as``.

        Raises:
            ValueError: When :func:`timed` was called without ``op``.
            RuntimeError: When this instance is already timing a block.
        """
        if self.op is None:
            raise ValueError("timed(...) needs op= when used as a context manager")
        if self._active is not None:
            raise RuntimeError(
                "this timed(...) instance is already timing a block; "
                "build one per block",
            )
        active = _ActiveTiming(op=self.op, started=time.perf_counter())
        trace_mod = _otel_trace()
        if trace_mod is not None:
            span_cm = trace_mod.get_tracer(_TRACER_NAME).start_as_current_span(
                f"{self.layer}.{self.op}",
                attributes={"tempest.layer": self.layer, "tempest.op": self.op},
                record_exception=False,
            )
            active.trace_mod = trace_mod
            active.span_cm = span_cm
            active.span = span_cm.__enter__()
        self._active = active
        return self

    def _exit(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Stop timing the block: record it, then close the span.

        Args:
            exc_type (type[BaseException] | None): Exception type, if any.
            exc (BaseException | None): What the block raised, if anything.
            tb (TracebackType | None): Its traceback.
        """
        active = self._active
        if active is None:
            return
        self._active = None
        elapsed_ms = (time.perf_counter() - active.started) * 1000.0
        self.elapsed_ms = elapsed_ms
        self.outcome = outcome_for_exception(exc)
        try:
            if exc is not None and active.span is not None:
                _record_span_error(active.trace_mod, active.span, exc)
            self._finish(active.op, elapsed_ms, exc)
        finally:
            if active.span_cm is not None:
                active.span_cm.__exit__(exc_type, exc, tb)

    def __enter__(self) -> Self:
        """Start timing a ``with`` block.

        Returns:
            Self: This instance.

        Raises:
            ValueError: When :func:`timed` was called without ``op``.
            RuntimeError: When this instance is already timing a block.
        """
        return self._enter()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Record the ``with`` block; an exception it raised propagates.

        Args:
            exc_type (type[BaseException] | None): Exception type, if any.
            exc (BaseException | None): What the block raised, if anything.
            tb (TracebackType | None): Its traceback.
        """
        self._exit(exc_type, exc, tb)

    async def __aenter__(self) -> Self:
        """Start timing an ``async with`` block.

        Returns:
            Self: This instance.

        Raises:
            ValueError: When :func:`timed` was called without ``op``.
            RuntimeError: When this instance is already timing a block.
        """
        return self._enter()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Record the ``async with`` block; an exception it raised propagates.

        Args:
            exc_type (type[BaseException] | None): Exception type, if any.
            exc (BaseException | None): What the block raised, if anything.
            tb (TracebackType | None): Its traceback.
        """
        self._exit(exc_type, exc, tb)


def timed(
    layer: str,
    op: str | None = None,
    *,
    threshold_ms: float = 0.0,
    level: int = logging.INFO,
    error_level: int = logging.ERROR,
    logger_name: str = DEFAULT_TIMING_LOGGER,
    sink: MetricSink | None = None,
    labels: Mapping[str, str] | None = None,
    exemplar: Mapping[str, JsonValue] | None = None,
) -> TimedOperation:
    """Time a function, or a block, and emit structured telemetry.

    Use it as a decorator on a sync or async function, or as a context
    manager around a block (``with timed("llm", op="chat"):`` or
    ``async with timed(...)``); the block form needs ``op``. Each call or
    block:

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
    5. When ``sink`` is given, calls ``sink.record("<layer>.<op>",
       duration_ms, outcome=..., labels=..., exemplar=...)`` with an outcome
       from :func:`~tempest_fastapi_sdk.metrics.outcome_for_exception`
       (``"ok"``, ``"error"``, ``"timeout"``, or ``"cancelled"``). The sink
       gets every call regardless of ``threshold_ms``, and a sink that raises
       is logged, never propagated.

    Args:
        layer (str): Architectural layer name (e.g. ``"controller"``,
            ``"service"``, ``"repository"``, ``"external"``).
        op (str | None): Operation identifier. Defaults to the wrapped
            callable's ``__qualname__``; required for the block form.
        threshold_ms (float): Minimum duration in milliseconds before a
            successful call emits a log line. Defaults to ``0.0`` (log every
            call). Failing calls are always logged regardless of threshold.
        level (int): Logging level for successful calls. Defaults to
            :data:`logging.INFO`.
        error_level (int): Logging level for failed calls. Defaults to
            :data:`logging.ERROR`.
        logger_name (str): Logger name receiving timing records. Defaults to
            :data:`DEFAULT_TIMING_LOGGER` (``"tempest.timing"``).
        sink (MetricSink | None): Where each measurement is recorded, under
            the key ``"<layer>.<op>"``. ``None`` (default) records nowhere.
        labels (Mapping[str, str] | None): Labels passed to the sink.
        exemplar (Mapping[str, JsonValue] | None): Exemplar passed to the
            sink.

    Returns:
        TimedOperation: A decorator preserving the wrapped callable's exact
        static type signature, which is also a sync and async context
        manager.

    Raises:
        ValueError: When ``layer`` is empty or ``threshold_ms`` is negative.
    """
    return TimedOperation(
        layer,
        op,
        threshold_ms=threshold_ms,
        level=level,
        error_level=error_level,
        logger_name=logger_name,
        sink=sink,
        labels=labels,
        exemplar=exemplar,
    )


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
    sink: MetricSink | None = None,
    labels: Mapping[str, str] | None = None,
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
        sink (MetricSink | None): Where every method call is recorded, under
            the key ``"<layer>.<ClassName>.<method>"``. ``None`` (default)
            records nowhere.
        labels (Mapping[str, str] | None): Labels passed to the sink.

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
                    sink=sink,
                    labels=labels,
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
    "TimedOperation",
    "clear_layer_timings",
    "get_layer_timings",
    "instrument_layer",
    "layer_timings_ctx",
    "record_layer_timing",
    "start_layer_timings",
    "timed",
]
