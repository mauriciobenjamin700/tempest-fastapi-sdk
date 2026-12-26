"""Tests for :mod:`tempest_fastapi_sdk.core.timing`."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from opentelemetry import trace as otel_trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from tempest_common.metrics import timing as timing_mod

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseController,
    BaseModel,
    BaseRepository,
    BaseSchema,
    BaseService,
)
from tempest_fastapi_sdk.core import (
    DEFAULT_TIMING_LOGGER,
    JSONFormatter,
    clear_layer_timings,
    clear_request_id,
    get_layer_timings,
    instrument_layer,
    record_layer_timing,
    set_request_id,
    start_layer_timings,
    timed,
)
from tests._mypy_cache import mypy_cache

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
TEST_LOGGER: str = "tempest.timing.test"


class _MonotonicClock:
    """Deterministic monotonic clock for timing tests."""

    def __init__(self, ticks_seconds: list[float]) -> None:
        """Initialize with a sequence of timestamps in seconds.

        Args:
            ticks_seconds (list[float]): Values returned on consecutive calls.
        """
        self._ticks: Iterator[float] = iter(ticks_seconds)

    def __call__(self) -> float:
        """Return the next configured timestamp in seconds.

        Returns:
            float: Simulated ``perf_counter`` reading.
        """
        return next(self._ticks)


class TestTimingValidation:
    """Reject malformed configuration at decoration time."""

    def test_empty_layer_raises(self) -> None:
        """Blank layer labels fail fast on ``timed`` and ``instrument_layer``."""
        with pytest.raises(ValueError, match="layer"):
            timed("   ")
        with pytest.raises(ValueError, match="layer"):
            instrument_layer("")

    def test_negative_threshold_raises(self) -> None:
        """Negative thresholds fail fast on ``timed`` and ``instrument_layer``."""
        with pytest.raises(ValueError, match="threshold_ms"):
            timed("service", threshold_ms=-1.0)
        with pytest.raises(ValueError, match="threshold_ms"):
            instrument_layer("service", threshold_ms=-0.5)


class TestLayerTimingsContext:
    """Per-request ContextVar accumulator lifecycle and isolation."""

    def test_unbound_returns_none_and_record_is_noop(self) -> None:
        """Outside a timing scope, reads return ``None`` and writes are no-ops."""
        assert get_layer_timings() is None
        record_layer_timing("service", 12.5)
        assert get_layer_timings() is None

    def test_bind_accumulate_snapshot_and_clear(self) -> None:
        """Accumulates per layer, returns defensive copy, and restores on clear."""
        token = start_layer_timings()
        try:
            assert get_layer_timings() == {}
            record_layer_timing("repository", 4.2)
            record_layer_timing("repository", 5.8)
            record_layer_timing("service", 12.0)

            snapshot = get_layer_timings()
            assert snapshot == {"repository": 10.0, "service": 12.0}
            assert snapshot is not None
            snapshot["service"] = 999.0
            assert get_layer_timings() == {"repository": 10.0, "service": 12.0}
        finally:
            clear_layer_timings(token)
        assert get_layer_timings() is None

    async def test_concurrent_tasks_do_not_bleed_timings(self) -> None:
        """Independent request scopes keep their accumulators isolated."""

        async def _worker(layer: str, ms: float) -> dict[str, float] | None:
            token = start_layer_timings()
            try:
                record_layer_timing(layer, ms)
                await asyncio.sleep(0.01)
                return get_layer_timings()
            finally:
                clear_layer_timings(token)

        first, second = await asyncio.gather(
            _worker("alpha", 10.0),
            _worker("beta", 25.0),
        )
        assert first == {"alpha": 10.0}
        assert second == {"beta": 25.0}


class TestTimedSync:
    """Synchronous function instrumentation with :func:`timed`."""

    def test_preserves_return_metadata_and_emits_structured_fields(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Sync ``@timed`` preserves metadata and emits expected structured fields."""
        monkeypatch.setattr(
            timing_mod.time, "perf_counter", _MonotonicClock([1.0, 1.0155])
        )

        @timed("service", logger_name=TEST_LOGGER)
        def compute_total(a: int, b: int) -> int:
            """Add two numbers."""
            return a + b

        assert compute_total.__name__ == "compute_total"
        assert compute_total.__doc__ == "Add two numbers."

        token = start_layer_timings()
        try:
            with caplog.at_level(logging.INFO, logger=TEST_LOGGER):
                result = compute_total(2, 3)
            recorded_timings = get_layer_timings()
        finally:
            clear_layer_timings(token)

        assert result == 5
        assert recorded_timings is not None
        assert recorded_timings["service"] == pytest.approx(15.5)

        records = [r for r in caplog.records if r.name == TEST_LOGGER]
        assert len(records) == 1
        rec = records[0]
        assert rec.levelno == logging.INFO
        assert rec.layer == "service"
        assert rec.op == compute_total.__qualname__
        assert rec.duration_ms == 15.5
        assert rec.outcome == "ok"
        assert not hasattr(rec, "error")
        assert re.fullmatch(
            rf"service\.{re.escape(compute_total.__qualname__)} ok 15\.5ms",
            rec.getMessage(),
        )

    def test_custom_op_level_and_threshold(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Fast calls below ``threshold_ms`` are not logged but still accumulated."""
        monkeypatch.setattr(
            timing_mod.time,
            "perf_counter",
            _MonotonicClock([10.0, 10.005, 20.0, 20.060]),
        )

        @timed(
            "repository",
            "fetch_user",
            threshold_ms=50.0,
            level=logging.WARNING,
            logger_name=TEST_LOGGER,
        )
        def fetch_user(user_id: int) -> str:
            return f"u-{user_id}"

        token = start_layer_timings()
        try:
            with caplog.at_level(logging.DEBUG, logger=TEST_LOGGER):
                assert fetch_user(1) == "u-1"
                assert fetch_user(2) == "u-2"
            accumulated = get_layer_timings()
        finally:
            clear_layer_timings(token)

        assert accumulated is not None
        assert accumulated["repository"] == pytest.approx(65.0)

        records = [r for r in caplog.records if r.name == TEST_LOGGER]
        assert len(records) == 1
        assert records[0].levelno == logging.WARNING
        assert records[0].op == "fetch_user"
        assert records[0].duration_ms == 60.0

    def test_error_always_logs_even_below_threshold(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Exceptions re-raise, log at ``error_level`` despite threshold."""
        monkeypatch.setattr(
            timing_mod.time, "perf_counter", _MonotonicClock([1.0, 1.002])
        )

        @timed(
            "service",
            "charge_card",
            threshold_ms=500.0,
            error_level=logging.CRITICAL,
            logger_name=TEST_LOGGER,
        )
        def charge_card() -> None:
            raise RuntimeError("card declined")

        token = start_layer_timings()
        try:
            with (
                caplog.at_level(logging.INFO, logger=TEST_LOGGER),
                pytest.raises(RuntimeError, match="card declined"),
            ):
                charge_card()
            accumulated = get_layer_timings()
        finally:
            clear_layer_timings(token)

        assert accumulated is not None
        assert accumulated["service"] == pytest.approx(2.0)

        records = [r for r in caplog.records if r.name == TEST_LOGGER]
        assert len(records) == 1
        rec = records[0]
        assert rec.levelno == logging.CRITICAL
        assert rec.outcome == "error"
        assert rec.error == "RuntimeError"
        assert rec.op == "charge_card"


class TestTimedAsync:
    """Asynchronous function instrumentation with :func:`timed`."""

    async def test_async_success_and_default_logger(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Async ``@timed`` uses ``DEFAULT_TIMING_LOGGER`` and emits expected fields."""
        monkeypatch.setattr(
            timing_mod.time, "perf_counter", _MonotonicClock([2.0, 2.025])
        )

        @timed("controller", "get_order")
        async def get_order(order_id: str) -> dict[str, str]:
            return {"id": order_id}

        token = start_layer_timings()
        try:
            with caplog.at_level(logging.INFO, logger=DEFAULT_TIMING_LOGGER):
                payload = await get_order("ord-1")
            accumulated = get_layer_timings()
        finally:
            clear_layer_timings(token)

        assert payload == {"id": "ord-1"}
        assert accumulated is not None
        assert accumulated["controller"] == pytest.approx(25.0)

        records = [r for r in caplog.records if r.name == DEFAULT_TIMING_LOGGER]
        assert len(records) == 1
        assert records[0].layer == "controller"
        assert records[0].op == "get_order"
        assert records[0].duration_ms == 25.0
        assert records[0].outcome == "ok"

    async def test_async_error_logs_and_reraises(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Async failure emits error outcome and propagates original exception."""
        monkeypatch.setattr(
            timing_mod.time, "perf_counter", _MonotonicClock([5.0, 5.01])
        )

        @timed("repository", "load_item", threshold_ms=1_000.0, logger_name=TEST_LOGGER)
        async def load_item() -> None:
            raise ValueError("missing row")

        with (
            caplog.at_level(logging.INFO, logger=TEST_LOGGER),
            pytest.raises(ValueError, match="missing row"),
        ):
            await load_item()

        records = [r for r in caplog.records if r.name == TEST_LOGGER]
        assert len(records) == 1
        assert records[0].levelno == logging.ERROR
        assert records[0].outcome == "error"
        assert records[0].error == "ValueError"


class TestTimedOpenTelemetry:
    """OpenTelemetry span creation and zero-overhead fallback when absent."""

    async def test_creates_nested_spans_and_correlates_json_logs(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Nested ``@timed`` calls create parent-child spans and JSON log trace IDs."""
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(otel_trace, "get_tracer", provider.get_tracer)

        formatter = JSONFormatter()
        formatted_lines: list[dict[str, object]] = []

        class _JsonCapture(logging.Handler):
            """Capture JSON-formatted log lines."""

            def emit(self, record: logging.LogRecord) -> None:
                formatted_lines.append(json.loads(formatter.format(record)))

        logger = logging.getLogger("tempest.timing.otel.test")
        logger.setLevel(logging.INFO)
        handler = _JsonCapture()
        logger.addHandler(handler)

        @timed("repository", "select_item", logger_name="tempest.timing.otel.test")
        async def select_item() -> str:
            return "item-1"

        @timed("service", "get_item", logger_name="tempest.timing.otel.test")
        async def get_item() -> str:
            return await select_item()

        req_token = set_request_id("req-otel-1")
        try:
            assert await get_item() == "item-1"
        finally:
            clear_request_id(req_token)
            logger.removeHandler(handler)
            provider.shutdown()

        spans = exporter.get_finished_spans()
        assert [s.name for s in spans] == [
            "repository.select_item",
            "service.get_item",
        ]
        repo_span, svc_span = spans
        assert repo_span.attributes is not None
        assert repo_span.attributes["tempest.layer"] == "repository"
        assert repo_span.attributes["tempest.op"] == "select_item"
        assert repo_span.parent is not None
        assert repo_span.parent.span_id == svc_span.context.span_id
        assert repo_span.context.trace_id == svc_span.context.trace_id

        assert len(formatted_lines) == 2
        repo_log, svc_log = formatted_lines
        assert repo_log["request_id"] == "req-otel-1"
        assert repo_log["trace_id"] == f"{repo_span.context.trace_id:032x}"
        assert repo_log["span_id"] == f"{repo_span.context.span_id:016x}"
        assert svc_log["trace_id"] == f"{svc_span.context.trace_id:032x}"
        assert svc_log["span_id"] == f"{svc_span.context.span_id:016x}"

    def test_sync_error_marks_span_as_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Sync exception records the exception event and sets ERROR status on span."""
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(otel_trace, "get_tracer", provider.get_tracer)

        @timed("service", "boom", logger_name=TEST_LOGGER)
        def boom() -> None:
            raise KeyError("nope")

        try:
            with pytest.raises(KeyError):
                boom()
        finally:
            provider.shutdown()

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].status.status_code == otel_trace.StatusCode.ERROR
        assert [ev.name for ev in spans[0].events] == ["exception"]

    async def test_async_error_records_exception_once(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Async exception yields one ``exception`` event and ERROR status on span."""
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(otel_trace, "get_tracer", provider.get_tracer)

        @timed("repository", "boom", logger_name=TEST_LOGGER)
        async def boom() -> None:
            raise ValueError("bad")

        try:
            with pytest.raises(ValueError):
                await boom()
        finally:
            provider.shutdown()

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].status.status_code == otel_trace.StatusCode.ERROR
        assert [ev.name for ev in spans[0].events] == ["exception"]

    async def test_no_op_when_opentelemetry_is_absent(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Without ``opentelemetry``, ``@timed`` still logs and accumulates cleanly."""
        monkeypatch.setitem(sys.modules, "opentelemetry", None)
        monkeypatch.setitem(sys.modules, "opentelemetry.trace", None)

        @timed("service", "sync_op", logger_name=TEST_LOGGER)
        def sync_op() -> int:
            return 7

        @timed("service", "async_op", logger_name=TEST_LOGGER)
        async def async_op() -> int:
            return 9

        token = start_layer_timings()
        try:
            with caplog.at_level(logging.INFO, logger=TEST_LOGGER):
                assert sync_op() == 7
                assert await async_op() == 9
            timings = get_layer_timings()
        finally:
            clear_layer_timings(token)

        assert timings is not None
        assert "service" in timings
        ops = [r.op for r in caplog.records if r.name == TEST_LOGGER]
        assert ops == ["sync_op", "async_op"]


class TestInstrumentLayer:
    """Class-level instrumentation with :func:`instrument_layer`."""

    async def test_descriptors_private_generators_and_no_double_wrap(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Skips private/dunder/properties/generators and never double-wraps."""

        @instrument_layer("service", logger_name=TEST_LOGGER, exclude=("skipped",))
        class SampleService:
            """Service exercising every Python descriptor and method kind."""

            def __init__(self, prefix: str) -> None:
                self._prefix: str = prefix

            @property
            def label(self) -> str:
                return f"svc:{self._prefix}"

            def sync_helper(self) -> str:
                return self._prefix

            def _private_async(self) -> str:
                return "private"

            async def _hidden(self) -> str:
                return "hidden"

            async def skipped(self) -> str:
                return "skipped"

            async def run(self) -> str:
                return await self._hidden()

            @timed("service", op="custom_op", logger_name=TEST_LOGGER)
            async def custom(self) -> str:
                return "custom"

            @classmethod
            async def make_tag(cls) -> str:
                return cls.__name__

            @staticmethod
            async def ping() -> str:
                return "pong"

            async def stream(self) -> AsyncIterator[int]:
                yield 1
                yield 2

        svc = SampleService("ok")
        assert isinstance(SampleService.label, property)
        assert svc.label == "svc:ok"

        with caplog.at_level(logging.INFO, logger=TEST_LOGGER):
            assert svc.sync_helper() == "ok"
            assert await svc.skipped() == "skipped"
            assert await svc.run() == "hidden"
            assert await svc.custom() == "custom"
            assert await SampleService.make_tag() == "SampleService"
            assert await SampleService.ping() == "pong"
            chunks = [item async for item in svc.stream()]
            assert chunks == [1, 2]

        ops = [r.op for r in caplog.records if r.name == TEST_LOGGER]
        assert ops == [
            "SampleService.run",
            "custom_op",
            "SampleService.make_tag",
            "SampleService.ping",
        ]

    def test_include_sync_wraps_sync_methods_and_skips_generators(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """``include_sync=True`` wraps sync methods, classmethods, and staticmethods."""

        @instrument_layer("domain", include_sync=True, logger_name=TEST_LOGGER)
        class Calculator:
            """Synchronous domain calculator."""

            def add(self, a: int, b: int) -> int:
                return a + b

            @classmethod
            def kind(cls) -> str:
                return cls.__name__

            @staticmethod
            def zero() -> int:
                return 0

            def seq(self) -> Iterator[int]:
                yield 1
                yield 2

        calc = Calculator()
        with caplog.at_level(logging.INFO, logger=TEST_LOGGER):
            assert calc.add(2, 3) == 5
            assert Calculator.kind() == "Calculator"
            assert Calculator.zero() == 0
            assert list(calc.seq()) == [1, 2]

        ops = [r.op for r in caplog.records if r.name == TEST_LOGGER]
        assert ops == ["Calculator.add", "Calculator.kind", "Calculator.zero"]

    async def test_subclass_of_instrumented_parent_is_not_double_wrapped(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Inheriting from an instrumented class does not emit duplicate records."""

        @instrument_layer("service", logger_name=TEST_LOGGER)
        class ParentService:
            async def inherited(self) -> str:
                return "parent"

            async def overridden(self) -> str:
                return "parent"

        @instrument_layer("service", logger_name=TEST_LOGGER)
        class ChildService(ParentService):
            async def overridden(self) -> str:
                return "child"

        child = ChildService()
        with caplog.at_level(logging.INFO, logger=TEST_LOGGER):
            assert await child.inherited() == "parent"
            assert await child.overridden() == "child"

        ops = [r.op for r in caplog.records if r.name == TEST_LOGGER]
        assert ops == ["ParentService.inherited", "ChildService.overridden"]

    async def test_works_on_base_controller_service_repository_stack(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Instruments inherited CRUD methods without mutating SDK base classes."""

        class _TimingItemModel(BaseModel):
            __tablename__ = "timing_layer_items"
            title: Mapped[str] = mapped_column(String(80), nullable=False)

        class _TimingItemResponse(BaseSchema):
            title: str

        @instrument_layer("repository", logger_name=TEST_LOGGER)
        class ItemRepository(BaseRepository[_TimingItemModel, _TimingItemResponse]):
            def __init__(self, session: AsyncSession) -> None:
                super().__init__(session, model=_TimingItemModel)

            def map_to_response(
                self,
                instance: _TimingItemModel,
            ) -> _TimingItemResponse:
                return _TimingItemResponse(title=instance.title)

        @instrument_layer("service", logger_name=TEST_LOGGER)
        class ItemService(BaseService[ItemRepository, _TimingItemResponse]):
            pass

        @instrument_layer("controller", logger_name=TEST_LOGGER)
        class ItemController(BaseController[ItemService]):
            pass

        assert not getattr(BaseRepository.get_by_id, "__tempest_timed__", False)
        assert not getattr(BaseService.get_by_id, "__tempest_timed__", False)
        assert not getattr(BaseController.get_by_id, "__tempest_timed__", False)

        db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
        await db.connect()
        try:
            async with db.engine.begin() as conn:
                await conn.run_sync(
                    lambda sync_conn: _TimingItemModel.__table__.create(
                        sync_conn,
                        checkfirst=True,
                    )
                )

            token = start_layer_timings()
            try:
                async with db.get_session_context() as session:
                    repo = ItemRepository(session)
                    svc = ItemService(repo)
                    ctrl = ItemController(svc)

                    with caplog.at_level(logging.INFO, logger=TEST_LOGGER):
                        created = await repo.add(_TimingItemModel(title="alpha"))
                        fetched = await ctrl.get_by_id(created.id)
                accumulated = get_layer_timings()
            finally:
                clear_layer_timings(token)
        finally:
            await db.disconnect()

        assert fetched.title == "alpha"
        assert accumulated is not None
        assert set(accumulated) == {"controller", "service", "repository"}
        ops = [r.op for r in caplog.records if r.name == TEST_LOGGER]
        assert "ItemRepository.add" in ops
        assert "ItemController.get_by_id" in ops
        assert "ItemService.get_by_id" in ops
        assert "ItemRepository.get_by_id" in ops


class TestTimingTypePreservation:
    """Verify mypy preserves exact function and class types under decorators."""

    def test_mypy_preserves_function_and_class_types(self) -> None:
        """``@timed`` and ``@instrument_layer`` preserve concrete static types."""
        snippet = """
from uuid import UUID

from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    BaseController,
    BaseModel,
    BaseRepository,
    BaseSchema,
    BaseService,
)
from tempest_fastapi_sdk.core import instrument_layer, timed


@timed("domain")
def add(a: int, b: int) -> int:
    return a + b


@timed("service", op="greet")
async def greet(name: str) -> str:
    return f"hi {name}"


class WidgetModel(BaseModel):
    __tablename__ = "mypy_timing_widgets"
    name: Mapped[str] = mapped_column(String(40), nullable=False)


class WidgetResponse(BaseSchema):
    name: str


@instrument_layer("repository")
class WidgetRepository(BaseRepository[WidgetModel, WidgetResponse]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, model=WidgetModel)

    def map_to_response(self, instance: WidgetModel) -> WidgetResponse:
        return WidgetResponse(name=instance.name)


@instrument_layer("service")
class WidgetService(BaseService[WidgetRepository, WidgetResponse]):
    pass


@instrument_layer("controller")
class WidgetController(BaseController[WidgetService]):
    pass


async def check(ctrl: WidgetController, widget_id: UUID) -> None:
    total = add(1, 2)
    reveal_type(total)
    msg = await greet("world")
    reveal_type(msg)
    widget = await ctrl.get_by_id(widget_id)
    reveal_type(widget)
"""
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "timing_type_probe.py"
            probe.write_text(snippet, encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "mypy",
                    "--config-file",
                    str(REPO_ROOT / "pyproject.toml"),
                    "--no-error-summary",
                    "--cache-dir",
                    str(mypy_cache("timing")),
                    str(probe),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
        output = proc.stdout + proc.stderr
        assert "error:" not in output, f"Unexpected mypy error:\n{output}"
        revealed = [
            line.split('Revealed type is "', 1)[1].rsplit('"', 1)[0]
            for line in output.splitlines()
            if 'Revealed type is "' in line
        ]
        assert revealed == [
            "int",
            "str",
            "timing_type_probe.WidgetResponse",
        ], output
