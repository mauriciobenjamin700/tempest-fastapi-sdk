"""What every host bridge offers, whichever machine it acts on.

Re-exported from :mod:`tempest_hostbridge.protocol` (``tempest-hostbridge``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_hostbridge.protocol``, the module
whose code reads it.
"""

from tempest_hostbridge.protocol import HostBridgeProtocol as HostBridgeProtocol

__all__: list[str] = [
    "HostBridgeProtocol",
]
