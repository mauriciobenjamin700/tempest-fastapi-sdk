"""Tests for :mod:`tempest_fastapi_sdk.metrics.prometheus`."""

from __future__ import annotations

import sys

import pytest
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk.metrics import (
    MetricSink,
    PrometheusSink,
    metric_name_for,
)


def _exemplar(registry: CollectorRegistry, name: str) -> dict[str, str] | None:
    """Return the labels of the first exemplar on ``name``'s bucket samples.

    Args:
        registry (CollectorRegistry): Where the histogram lives.
        name (str): The histogram's metric name.

    Returns:
        dict[str, str] | None: The exemplar labels, or ``None`` when no
        bucket carries one.
    """
    for family in registry.collect():
        if family.name != name:
            continue
        for sample in family.samples:
            if sample.exemplar is not None:
                return dict(sample.exemplar.labels)
    return None


class TestMetricNameFor:
    @pytest.mark.parametrize(
        ("namespace", "key", "suffix", "expected"),
        [
            ("app", "llm.chat", "_duration_seconds", "app_llm_chat_duration_seconds"),
            ("", "tasks.send-email", "", "tasks_send_email"),
            ("app", "GET /items/{item_id}", "", "app_GET_items_item_id"),
            ("", "1st.key", "", "_1st_key"),
        ],
    )
    def test_sanitizes(
        self, namespace: str, key: str, suffix: str, expected: str
    ) -> None:
        assert metric_name_for(namespace, key, suffix) == expected

    def test_rejects_a_key_with_no_valid_character(self) -> None:
        with pytest.raises(ValueError, match="no valid Prometheus name"):
            metric_name_for("app", "...")


class TestPrometheusSink:
    def test_is_a_metric_sink(self) -> None:
        assert isinstance(PrometheusSink(CollectorRegistry()), MetricSink)

    def test_records_seconds_by_outcome_and_labels(self) -> None:
        registry = CollectorRegistry()
        sink = PrometheusSink(registry, namespace="app")

        sink.record("llm.chat", 250.0, labels={"model": "m1"})
        sink.record("llm.chat", 750.0, outcome="timeout", labels={"model": "m1"})

        ok = {"outcome": "ok", "model": "m1"}
        timeout = {"outcome": "timeout", "model": "m1"}
        name = "app_llm_chat_duration_seconds"
        assert registry.get_sample_value(f"{name}_count", ok) == 1.0
        assert registry.get_sample_value(f"{name}_sum", ok) == 0.25
        assert registry.get_sample_value(f"{name}_sum", timeout) == 0.75

    def test_default_buckets_are_prometheus_client_defaults(self) -> None:
        registry = CollectorRegistry()
        PrometheusSink(registry).record("k", 1.0)
        assert (
            registry.get_sample_value(
                "tempest_k_duration_seconds_bucket", {"outcome": "ok", "le": "10.0"}
            )
            == 1.0
        )

    def test_key_buckets_override_buckets(self) -> None:
        registry = CollectorRegistry()
        sink = PrometheusSink(
            registry,
            buckets=(0.1, 1.0),
            key_buckets={"llm.chat": (30.0, 120.0)},
        )
        sink.record("llm.chat", 45_000.0)
        sink.record("db.query", 50.0)

        assert (
            registry.get_sample_value(
                "tempest_llm_chat_duration_seconds_bucket",
                {"outcome": "ok", "le": "120.0"},
            )
            == 1.0
        )
        assert (
            registry.get_sample_value(
                "tempest_db_query_duration_seconds_bucket",
                {"outcome": "ok", "le": "0.1"},
            )
            == 1.0
        )

    def test_label_names_are_fixed_by_the_first_call(self) -> None:
        sink = PrometheusSink(CollectorRegistry())
        sink.record("k", 1.0, labels={"model": "m"})
        with pytest.raises(ValueError, match="first recorded with labels"):
            sink.record("k", 1.0, labels={"provider": "p"})

    def test_outcome_label_is_reserved(self) -> None:
        sink = PrometheusSink(CollectorRegistry())
        with pytest.raises(ValueError, match="reserved"):
            sink.record("k", 1.0, labels={"outcome": "x"})

    def test_two_keys_with_one_name_are_refused(self) -> None:
        sink = PrometheusSink(CollectorRegistry())
        sink.record("llm.chat", 1.0)
        with pytest.raises(ValueError, match="both map to"):
            sink.record("llm-chat", 1.0)

    def test_exemplar_is_attached(self) -> None:
        registry = CollectorRegistry()
        sink = PrometheusSink(registry)
        sink.record("k", 10.0, exemplar={"request_id": "r1", "tokens": 42})
        assert _exemplar(registry, "tempest_k_duration_seconds") == {
            "request_id": "r1",
            "tokens": "42",
        }

    def test_invalid_exemplar_names_are_left_out(self) -> None:
        registry = CollectorRegistry()
        sink = PrometheusSink(registry)
        sink.record("k", 10.0, exemplar={"request-id": "r1", "__x": "y", "ok": "1"})
        assert _exemplar(registry, "tempest_k_duration_seconds") == {"ok": "1"}

    def test_oversized_exemplar_is_dropped_and_counted_once(self) -> None:
        registry = CollectorRegistry()
        sink = PrometheusSink(registry)
        sink.record("k", 10.0, exemplar={"trace": "x" * 200})
        assert _exemplar(registry, "tempest_k_duration_seconds") is None
        assert (
            registry.get_sample_value(
                "tempest_k_duration_seconds_count", {"outcome": "ok"}
            )
            == 1.0
        )

    def test_gauge_with_and_without_labels(self) -> None:
        registry = CollectorRegistry()
        sink = PrometheusSink(registry, namespace="app")
        sink.set_gauge("pool.in_use", 3.0)
        sink.set_gauge("queue.depth", 7.0, labels={"queue": "emails"})
        sink.set_gauge("queue.depth", 5.0, labels={"queue": "emails"})

        assert registry.get_sample_value("app_pool_in_use") == 3.0
        assert registry.get_sample_value("app_queue_depth", {"queue": "emails"}) == 5.0
        with pytest.raises(ValueError, match="first set with labels"):
            sink.set_gauge("queue.depth", 1.0)

    def test_needs_the_extra(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(sys.modules, "prometheus_client", None)
        with pytest.raises(ImportError, match=r"\[prometheus\] extra"):
            PrometheusSink(CollectorRegistry())
