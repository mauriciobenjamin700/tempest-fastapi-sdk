"""SQLite persistence for the simulated Orders API, across restarts."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Final

from tempest_fastapi_sdk.testing.fakes.mercado_pago.orders_api import (
    FakeOrdersSnapshot,
)

STATE_SCHEMA: Final[tuple[str, ...]] = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS orders ("
    "position INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, body TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS replies ("
    "key TEXT PRIMARY KEY, route TEXT NOT NULL, content BLOB NOT NULL, "
    "status INTEGER NOT NULL, answer TEXT NOT NULL)",
)
"""Tables :class:`SqliteOrdersStateStore` creates on first use.

``orders.position`` keeps creation order, which
:meth:`~tempest_fastapi_sdk.testing.fakes.FakeMercadoPagoOrdersAPI.find_order_id`
relies on to pick the most recent order of an ``external_reference``.
"""


class SqliteOrdersStateStore:
    """Keep a simulator's orders in a SQLite file.

    ``tempest mercado-pago fake-api --state-file <path>`` wires it through
    :func:`~tempest_fastapi_sdk.testing.fakes.make_fake_orders_app`: the
    state is loaded when the app is built and saved after every ``POST``,
    so a restarted ``fake-api`` still knows the orders a service created
    before it — and a pending Pix can still be paid, expired or refunded.

    Each :meth:`save` rewrites the whole state in one transaction. That is
    fine for a simulator holding a few hundred orders, and keeps the file
    always equal to one complete snapshot. Uses the standard library's
    ``sqlite3`` only.
    """

    def __init__(self, path: str | Path) -> None:
        """Point the store at a file; nothing is opened yet.

        Args:
            path (str | Path): The SQLite file. Created, with its parent
                directories, on the first :meth:`save`.
        """
        self.path: Path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        """Open the file and create the tables when missing.

        Returns:
            sqlite3.Connection: An open connection; the caller closes it.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        for statement in STATE_SCHEMA:
            connection.execute(statement)
        return connection

    def load(self) -> FakeOrdersSnapshot | None:
        """Read the saved state.

        Returns:
            FakeOrdersSnapshot | None: The state of the last :meth:`save`;
            ``None`` when the file does not exist or nothing was saved
            yet.
        """
        if not self.path.exists():
            return None
        with closing(self._connect()) as connection:
            meta = dict(connection.execute("SELECT key, value FROM meta").fetchall())
            if "instance" not in meta:
                return None
            orders: dict[str, dict[str, Any]] = {
                order_id: json.loads(body)
                for order_id, body in connection.execute(
                    "SELECT id, body FROM orders ORDER BY position"
                )
            }
            replies: dict[str, tuple[str, bytes, int, Any]] = {
                key: (route, bytes(content), status, json.loads(answer))
                for key, route, content, status, answer in connection.execute(
                    "SELECT key, route, content, status, answer FROM replies"
                )
            }
        return FakeOrdersSnapshot(
            orders=orders,
            replies=replies,
            instance=meta["instance"],
            minted=int(meta["minted"]),
        )

    def save(self, snapshot: FakeOrdersSnapshot) -> None:
        """Replace the saved state with ``snapshot``, atomically.

        Args:
            snapshot (FakeOrdersSnapshot): The state to keep, as
                :meth:`~tempest_fastapi_sdk.testing.fakes.FakeMercadoPagoOrdersAPI.snapshot`
                returned it.
        """
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM meta")
            connection.execute("DELETE FROM orders")
            connection.execute("DELETE FROM replies")
            connection.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                [("instance", snapshot.instance), ("minted", str(snapshot.minted))],
            )
            connection.executemany(
                "INSERT INTO orders (position, id, body) VALUES (?, ?, ?)",
                [
                    (position, order_id, json.dumps(order))
                    for position, (order_id, order) in enumerate(
                        snapshot.orders.items()
                    )
                ],
            )
            connection.executemany(
                "INSERT INTO replies (key, route, content, status, answer) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (key, route, content, status, json.dumps(answer))
                    for key, (
                        route,
                        content,
                        status,
                        answer,
                    ) in snapshot.replies.items()
                ],
            )


__all__: list[str] = ["STATE_SCHEMA", "SqliteOrdersStateStore"]
