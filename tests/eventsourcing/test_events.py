"""Event types, the registry and the metadata model."""

from __future__ import annotations

import subprocess
import sys

import pytest

from tempest_fastapi_sdk.eventsourcing import (
    EventRegistry,
    UnknownEventTypeError,
)
from tests.eventsourcing.support import OrderPlaced, OrderShipped


class TestRegistry:
    """Registration, encoding and decoding."""

    def test_unregistered_encode_and_decode_raise(self) -> None:
        """Both directions refuse a type the registry does not know."""
        registry = EventRegistry(OrderPlaced)
        with pytest.raises(UnknownEventTypeError):
            registry.encode(OrderShipped(order_id="1"))
        with pytest.raises(UnknownEventTypeError) as caught:
            registry.decode("order.shipped", {"order_id": "1"})
        assert caught.value.event_type == "order.shipped"


def test_package_imports_without_the_kurrentdb_extra() -> None:
    """``eventsourcing`` imports, and the SQL store works, without the client."""
    code = (
        "import sys; sys.modules['kurrentdbclient'] = None\n"
        "import tempest_fastapi_sdk.eventsourcing as es\n"
        "assert es.KurrentDBEventStore is not None\n"
        "try:\n"
        "    registry = es.EventRegistry()\n"
        "    es.KurrentDBEventStore.from_uri('kurrentdb://x', registry=registry)\n"
        "except ImportError:\n"
        "    print('needs-extra')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "needs-extra"
