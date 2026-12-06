"""The simulated Orders API keeps its orders in SQLite across restarts.

A restart is a new simulator built over the same file; the subprocess test
stops a real ``tempest mercado-pago fake-api --state-file`` and starts
another one, which is what a ``docker compose restart`` does.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from tempest_fastapi_sdk.testing.fakes.mercado_pago import (
    FAKE_CONTROL_PREFIX,
    FakeMercadoPagoOrdersAPI,
    SqliteOrdersStateStore,
    make_fake_orders_app,
)

SERVER_START_TIMEOUT: float = 20.0
"""Seconds a ``fake-api`` subprocess has to start answering."""


def pix_body(reference: str = "pedido-1") -> dict[str, Any]:
    """Build a Pix create body like the adapter sends.

    Args:
        reference (str): The ``external_reference``.

    Returns:
        dict[str, Any]: The body.
    """
    return {
        "type": "online",
        "processing_mode": "automatic",
        "total_amount": "19.90",
        "external_reference": reference,
        "payer": {"email": "comprador@example.com"},
        "transactions": {
            "payments": [
                {
                    "amount": "19.90",
                    "payment_method": {"id": "pix", "type": "bank_transfer"},
                }
            ]
        },
    }


async def create_order(
    state_file: Path, key: str, reference: str = "pedido-1"
) -> dict[str, Any]:
    """Create a Pix order on a fresh app over ``state_file``.

    Args:
        state_file (Path): The SQLite file.
        key (str): The ``X-Idempotency-Key``.
        reference (str): The ``external_reference``.

    Returns:
        dict[str, Any]: The created order.
    """
    app = make_fake_orders_app(FakeMercadoPagoOrdersAPI(), state_file=state_file)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://fake"
    ) as client:
        response = await client.post(
            "/v1/orders", json=pix_body(reference), headers={"X-Idempotency-Key": key}
        )
    return dict(response.json())


class TestStore:
    """:class:`SqliteOrdersStateStore` on its own."""

    def test_a_missing_file_loads_nothing(self, tmp_path: Path) -> None:
        """No file yet: ``load`` is ``None`` and creates nothing."""
        store = SqliteOrdersStateStore(tmp_path / "state.sqlite")

        assert store.load() is None
        assert not store.path.exists()

    def test_save_then_load_is_the_same_snapshot(self, tmp_path: Path) -> None:
        """Orders, replies, instance and counter come back equal, in order."""
        api = FakeMercadoPagoOrdersAPI()
        with httpx.Client(transport=api.transport()) as client:
            for key in ("a", "b"):
                client.post(
                    "https://api/v1/orders",
                    json=pix_body(),
                    headers={"X-Idempotency-Key": key},
                )
        store = SqliteOrdersStateStore(tmp_path / "nested" / "state.sqlite")

        store.save(api.snapshot())
        loaded = store.load()

        assert loaded == api.snapshot()
        assert loaded is not None
        assert list(loaded.orders) == api.order_ids


class TestAppRestart:
    """``make_fake_orders_app(state_file=...)`` built twice over one file."""

    async def test_an_order_survives_and_can_be_paid(self, tmp_path: Path) -> None:
        """A Pix created before the restart is read and paid after it."""
        state_file = tmp_path / "state.sqlite"
        created = await create_order(state_file, "k1")

        app = make_fake_orders_app(FakeMercadoPagoOrdersAPI(), state_file=state_file)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fake"
        ) as client:
            read = await client.get(f"/v1/orders/{created['id']}")
            paid = await client.post(f"{FAKE_CONTROL_PREFIX}/orders/pedido-1/pay")

        third = FakeMercadoPagoOrdersAPI()
        make_fake_orders_app(third, state_file=state_file)

        assert read.status_code == 200
        assert read.json()["status"] == "action_required"
        assert paid.json()["order"]["status"] == "processed"
        assert third.order(created["id"])["status"] == "processed"

    async def test_a_retry_replays_and_new_ids_do_not_collide(
        self, tmp_path: Path
    ) -> None:
        """The same idempotency key replays; a new order gets a new id."""
        state_file = tmp_path / "state.sqlite"
        first = await create_order(state_file, "k1")

        replayed = await create_order(state_file, "k1")
        second = await create_order(state_file, "k2", reference="pedido-2")

        api = FakeMercadoPagoOrdersAPI()
        make_fake_orders_app(api, state_file=state_file)

        assert replayed["id"] == first["id"]
        assert second["id"] != first["id"]
        assert api.order_ids == [first["id"], second["id"]]

    async def test_without_a_file_nothing_is_written(self, tmp_path: Path) -> None:
        """The default keeps the state in memory and writes no file."""
        app = make_fake_orders_app(FakeMercadoPagoOrdersAPI())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fake"
        ) as client:
            await client.post("/v1/orders", json=pix_body())

        assert list(tmp_path.iterdir()) == []


def free_port() -> int:
    """Pick a free loopback TCP port.

    Returns:
        int: The port.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def start_fake_api(state_file: Path, port: int) -> subprocess.Popen[bytes]:
    """Start ``tempest mercado-pago fake-api`` and wait until it answers.

    Args:
        state_file (Path): The ``--state-file``.
        port (int): The ``--port``.

    Returns:
        subprocess.Popen[bytes]: The running server.

    Raises:
        AssertionError: If it does not answer within
            :data:`SERVER_START_TIMEOUT`.
    """
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "tempest_fastapi_sdk.cli.main",
            "mercado-pago",
            "fake-api",
            "--port",
            str(port),
            "--state-file",
            str(state_file),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    deadline = time.monotonic() + SERVER_START_TIMEOUT
    while time.monotonic() < deadline:
        try:
            httpx.get(f"http://127.0.0.1:{port}{FAKE_CONTROL_PREFIX}/orders")
        except httpx.TransportError:
            time.sleep(0.1)
            continue
        return process
    process.kill()
    raise AssertionError("fake-api did not start")


def stop(process: subprocess.Popen[bytes]) -> None:
    """Stop a server started by :func:`start_fake_api`.

    Args:
        process (subprocess.Popen[bytes]): The server.
    """
    process.terminate()
    process.wait(timeout=10)


def test_a_restarted_fake_api_process_still_knows_the_order(tmp_path: Path) -> None:
    """Across processes: create on one ``fake-api``, pay on the next one."""
    state_file = tmp_path / "state.sqlite"
    port = free_port()
    base = f"http://127.0.0.1:{port}"

    first: subprocess.Popen[bytes] = start_fake_api(state_file, port)
    try:
        created = httpx.post(f"{base}/v1/orders", json=pix_body()).json()
    finally:
        stop(first)

    second: subprocess.Popen[bytes] = start_fake_api(state_file, port)
    try:
        paid = httpx.post(f"{base}{FAKE_CONTROL_PREFIX}/orders/{created['id']}/pay")
        read = httpx.get(f"{base}/v1/orders/{created['id']}")
    finally:
        stop(second)

    assert first.pid != second.pid
    assert paid.status_code == 200
    assert read.json()["status"] == "processed"
