"""SQLite persistence for the simulated Orders API, across restarts.

Re-exported from :mod:`tempest_integrations.testing.mercado_pago.state`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.mercado_pago.state import STATE_SCHEMA as STATE_SCHEMA
from tempest_integrations.testing.mercado_pago.state import (
    SqliteOrdersStateStore as SqliteOrdersStateStore,
)

__all__: list[str] = [
    "STATE_SCHEMA",
    "SqliteOrdersStateStore",
]
