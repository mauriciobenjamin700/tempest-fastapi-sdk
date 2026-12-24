"""Offline-first sync of records a user owns.

* :class:`OwnedSyncService` — idempotent push by client-generated ``id``
  (an atomic upsert with the owner in its ``WHERE``), pull by watermark,
  and deletion that leaves a tombstone. Another account's record answers
  ``404``. The owner key is a ``UUID`` or an ``int``;
* :func:`make_sync_router` — the four routes of a resource.

The pull side is :meth:`~tempest_fastapi_sdk.BaseRepository.changes_since`.

Re-exports use the PEP 484 ``from x import Y as Y`` form combined with
``__all__`` so every type-checker accepts them.
"""

from tempest_fastapi_sdk.sync.router import make_sync_router as make_sync_router
from tempest_fastapi_sdk.sync.service import OwnedSyncService as OwnedSyncService

__all__: list[str] = [
    "OwnedSyncService",
    "make_sync_router",
]
