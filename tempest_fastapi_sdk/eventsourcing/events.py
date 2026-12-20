"""Event types shared by every event store backend.

Re-exported from :mod:`tempest_common.eventsourcing.events`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.eventsourcing.events``, the module whose code reads it.
"""

from tempest_common.eventsourcing.events import AppendResult as AppendResult
from tempest_common.eventsourcing.events import DomainEvent as DomainEvent
from tempest_common.eventsourcing.events import EventMetadata as EventMetadata
from tempest_common.eventsourcing.events import EventRegistry as EventRegistry
from tempest_common.eventsourcing.events import RecordedEvent as RecordedEvent
from tempest_common.eventsourcing.events import Snapshot as Snapshot
from tempest_common.eventsourcing.events import StreamStateEnum as StreamStateEnum
from tempest_common.eventsourcing.events import (
    UnknownEventTypeError as UnknownEventTypeError,
)
from tempest_common.eventsourcing.events import (
    _check_expected_version as _check_expected_version,
)
from tempest_common.eventsourcing.events import (
    _expected_version_label as _expected_version_label,
)

__all__: list[str] = [
    "AppendResult",
    "DomainEvent",
    "EventMetadata",
    "EventRegistry",
    "RecordedEvent",
    "Snapshot",
    "StreamStateEnum",
    "UnknownEventTypeError",
]
