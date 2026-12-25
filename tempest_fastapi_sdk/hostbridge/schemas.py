"""Request and response schemas of the host bridge.

Re-exported from :mod:`tempest_hostbridge.schemas` (``tempest-hostbridge``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_hostbridge.schemas``, the module
whose code reads it.
"""

from tempest_hostbridge.schemas import CommandResultSchema as CommandResultSchema
from tempest_hostbridge.schemas import CommandSchema as CommandSchema
from tempest_hostbridge.schemas import DirectoryListingSchema as DirectoryListingSchema
from tempest_hostbridge.schemas import FileContentSchema as FileContentSchema
from tempest_hostbridge.schemas import FileDeleteSchema as FileDeleteSchema
from tempest_hostbridge.schemas import FileInfoSchema as FileInfoSchema
from tempest_hostbridge.schemas import FilePickResultSchema as FilePickResultSchema
from tempest_hostbridge.schemas import FilePickSchema as FilePickSchema
from tempest_hostbridge.schemas import FileWriteSchema as FileWriteSchema
from tempest_hostbridge.schemas import HostInfoSchema as HostInfoSchema
from tempest_hostbridge.schemas import HostMessageSchema as HostMessageSchema
from tempest_hostbridge.schemas import HostPdfSchema as HostPdfSchema
from tempest_hostbridge.schemas import PowerActionSchema as PowerActionSchema

__all__: list[str] = [
    "CommandResultSchema",
    "CommandSchema",
    "DirectoryListingSchema",
    "FileContentSchema",
    "FileDeleteSchema",
    "FileInfoSchema",
    "FilePickResultSchema",
    "FilePickSchema",
    "FileWriteSchema",
    "HostInfoSchema",
    "HostMessageSchema",
    "HostPdfSchema",
    "PowerActionSchema",
]
