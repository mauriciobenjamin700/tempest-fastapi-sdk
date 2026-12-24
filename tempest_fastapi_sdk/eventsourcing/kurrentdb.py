"""Event store on KurrentDB, through the official ``kurrentdbclient``.

Re-exported from :mod:`tempest_common.eventsourcing.kurrentdb`
(``tempest-common``). Every name below is the object defined there, not a copy.
Requires the ``kurrentdb`` extra; the client is imported on the first
connection, so importing this package does not need it.

The common code raises ``WrongExpectedVersionError`` through
``tempest_common.errors.make_error``. This package imports the SDK exceptions,
which registers them, so an append with a stale version raises
:class:`~tempest_fastapi_sdk.exceptions.eventsourcing.WrongExpectedVersionException`.
"""

from tempest_common.eventsourcing.kurrentdb import (
    SNAPSHOT_EVENT_TYPE as SNAPSHOT_EVENT_TYPE,
)
from tempest_common.eventsourcing.kurrentdb import (
    KurrentDBEventStore as KurrentDBEventStore,
)

__all__: list[str] = [
    "SNAPSHOT_EVENT_TYPE",
    "KurrentDBEventStore",
]
